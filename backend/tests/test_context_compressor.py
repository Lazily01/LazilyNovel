"""上下文压缩器（context_compressor）测试。

覆盖：token 估算 / 轮次识别 / 三级降级（tool截断、轮次超限、token超限压缩/丢弃）。
"""
from __future__ import annotations

from app.services.context_compressor import (
    COMPRESS_THRESHOLD,
    compress_context,
    compress_turn_to_text_only,
    estimate_tokens,
    estimate_total_tokens,
    identify_turns,
    truncate_historical_tool_results,
)


def test_estimate_tokens_cjk_heavier():
    """中文按 1.5 token/字估算（宁可高估）。"""
    cjk = estimate_tokens("角色性格谨慎")
    ascii_ = estimate_tokens("hello world")
    assert cjk > len("角色性格谨慎")  # 1.5x > 1x
    assert ascii_ < len("hello world") * 0.5  # 0.3x 每字符


def test_identify_turns_groups_by_user():
    msgs = [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "tool", "content": "c"},
        {"role": "user", "content": "d"},
    ]
    turns = identify_turns(msgs)
    assert len(turns) == 2
    assert turns[0][0]["content"] == "a"
    assert turns[1][0]["content"] == "d"


def test_compress_turn_to_text_only_keeps_qa():
    turn = [
        {"role": "user", "content": "问"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "f"}}]},
        {"role": "tool", "content": "result"},
        {"role": "assistant", "content": "最终答案"},
    ]
    compressed = compress_turn_to_text_only(turn)
    assert [m["role"] for m in compressed] == ["user", "assistant"]
    assert compressed[1]["content"] == "最终答案"


def test_truncate_historical_tool_results():
    msgs = [
        {"role": "user", "content": "q1"},
        {"role": "tool", "content": "x" * 9000},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q2"},  # 当前轮次起点
        {"role": "tool", "content": "y" * 9000},  # 当前轮次不截断
    ]
    truncate_historical_tool_results(msgs, max_chars=1000)
    assert len(msgs[1]["content"]) <= 1000 + 20  # 历史截断
    assert len(msgs[4]["content"]) == 9000  # 当前轮次保持


def test_compress_noop_for_short_context():
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]
    assert compress_context(msgs) is msgs  # 少于3条直接返回原引用


def test_compress_drops_old_turns_when_over_limit():
    """轮次超限（>30）且 token 超限 → 丢弃前一半，保留最近对话。"""
    msgs = []
    for i in range(40):
        # 每条消息较长（约 3K tokens），让总 token 远超 max_tokens（触发压缩）
        msgs.append({"role": "user", "content": f"问题{i}：" + "背景设定" * 200})
        msgs.append({"role": "assistant", "content": f"回答{i}：" + "详细分析" * 200})
    compressed = compress_context(msgs, {"max_turns": 30, "max_tokens": 30_000})
    assert len(compressed) < len(msgs)
    # 保留的是最近的轮次
    assert any("问题39" in m["content"] for m in compressed)
    assert not any("问题0" in m["content"] for m in compressed)


def test_compress_to_text_when_few_turns_and_over_tokens():
    """少轮次 + token 超限 → 压缩为纯文本（保留QA，丢tool链）。"""
    msgs = [
        {"role": "user", "content": "查一下张三"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "search", "arguments": "{}"}}]},
        {"role": "tool", "content": "x" * 50_000},  # 巨大 tool 结果
        {"role": "assistant", "content": "张三性格谨慎"},
    ]
    compressed = compress_context(msgs, {"max_turns": 30, "max_tokens": 5_000})
    # 少轮次（1轮<5）→ 压缩为纯文本
    assert len(compressed) <= 2
    assert estimate_total_tokens(compressed) < estimate_total_tokens(msgs)
    assert all(m["role"] in ("user", "assistant") for m in compressed)
