"""对话上下文压缩器（移植自 WxClaw contextCompressor，参考 CowAgent 三级降级策略）。

在长对话（AI 写作助手 / agent 工具循环）中确保 messages 不超出模型上下文窗口：

三级降级：
  1) 历史 tool_result 截断：非当前轮次的 tool 结果截断到 max_result_chars
  2) 轮次超限：超过 max_turns 时丢弃前一半轮次
  3) token 估算超限：
     - 少轮次（<5）：压缩所有轮次为纯文本（只保留 user提问 + assistant最终回复）
     - 多轮次（≥5）：丢弃前一半轮次

消息格式（OpenAI 兼容）：
  {"role": "user", "content": "..."}
  {"role": "assistant", "content": "...", "tool_calls": [...]}
  {"role": "tool", "tool_call_id": "...", "content": "..."}
"""
from __future__ import annotations

import re
from typing import Any

DEFAULT_MAX_TURNS = 20
DEFAULT_MAX_TOKENS = 120_000  # 128K 窗口留 8K 给 system + response
DEFAULT_MAX_RESULT_CHARS = 8_000
COMPRESS_THRESHOLD = 5  # 少于此轮次数时走压缩而非丢弃

# token 估算：CJK 约 1.5 token/字，ASCII 约 0.3 token/字符（4 字符≈1 token）。
# 安全阈值宁可高估（早压缩），避免低估导致上下文超限被模型拒绝。
_RE_CJK = re.compile(r"[\u3000-\u9fff\uf900-\ufaff]")


def estimate_tokens(text: Any) -> int:
    if not text:
        return 0
    s = text if isinstance(text, str) else str(text)
    n = 0
    for ch in s:
        n += 1.5 if _RE_CJK.match(ch) else 0.3
    return int(n) + 1


def estimate_message_tokens(msg: dict) -> int:
    total = 4  # 每条消息固定开销
    content = msg.get("content")
    if content:
        total += estimate_tokens(content)
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        total += estimate_tokens(fn.get("name") or "")
        total += estimate_tokens(fn.get("arguments") or "")
    return total


def estimate_total_tokens(messages: list[dict]) -> int:
    return sum(estimate_message_tokens(m) for m in messages)


def identify_turns(messages: list[dict]) -> list[list[dict]]:
    """把 messages 按完整对话轮次分组（user 消息为轮次起点）。"""
    turns: list[list[dict]] = []
    current: list[dict] = []
    for msg in messages:
        if msg.get("role") == "user":
            if current:
                turns.append(current)
            current = [msg]
        else:
            current.append(msg)
    if current:
        turns.append(current)
    return turns


def compress_turn_to_text_only(turn_messages: list[dict]) -> list[dict]:
    """压缩一个轮次为纯文本：只保留 user 提问 + assistant 最终回复。"""
    user_text = ""
    last_assistant_text = ""
    for msg in turn_messages:
        if msg.get("role") == "user" and not user_text and msg.get("content"):
            user_text = str(msg["content"])
        elif msg.get("role") == "assistant" and msg.get("content"):
            text = str(msg["content"])
            if text.strip():
                last_assistant_text = text
    result: list[dict] = []
    if user_text:
        result.append({"role": "user", "content": user_text})
    if last_assistant_text:
        result.append({"role": "assistant", "content": last_assistant_text})
    return result


def truncate_historical_tool_results(
    messages: list[dict],
    max_chars: int = DEFAULT_MAX_RESULT_CHARS,
) -> None:
    """截断历史轮次中的 tool_result（原地修改；当前轮次保持完整）。"""
    if len(messages) < 3:
        return
    current_turn_start = len(messages)
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "user":
            current_turn_start = i
            break
    for i in range(current_turn_start):
        m = messages[i]
        if m.get("role") == "tool" and m.get("content"):
            content = m["content"]
            if len(content) > max_chars:
                messages[i] = {
                    **m,
                    "content": content[:max_chars] + "\n…(历史结果已截断)",
                }


def compress_context(messages: list[dict], opts: dict | None = None) -> list[dict]:
    """压缩对话上下文（主入口）。返回压缩后的消息数组（不修改原数组）。"""
    if not messages or len(messages) < 3:
        return messages

    opts = opts or {}
    max_turns = opts.get("max_turns") or DEFAULT_MAX_TURNS
    max_tokens = opts.get("max_tokens") or DEFAULT_MAX_TOKENS
    max_result_chars = opts.get("max_result_chars") or DEFAULT_MAX_RESULT_CHARS

    result = [{**m} for m in messages]

    # 第一级：截断历史 tool_result
    truncate_historical_tool_results(result, max_result_chars)

    current_tokens = estimate_total_tokens(result)
    if current_tokens <= max_tokens:
        return result

    # 第二级：轮次超限 → 丢弃前一半
    turns = identify_turns(result)
    if len(turns) > max_turns:
        removed = len(turns) // 2
        turns = turns[removed:]
        result = [m for turn in turns for m in turn]

    current_tokens = estimate_total_tokens(result)
    if current_tokens <= max_tokens:
        return result

    # 第三级：token 仍超限
    turns = identify_turns(result)
    if len(turns) < COMPRESS_THRESHOLD:
        # 少轮次：压缩所有轮次为纯文本
        return [m for turn in turns for m in compress_turn_to_text_only(turn)]

    # 多轮次：丢弃前一半
    removed = len(turns) // 2
    kept = turns[removed:]
    return [m for turn in kept for m in turn]
