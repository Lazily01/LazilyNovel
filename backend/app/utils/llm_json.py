"""LLM 输出 JSON 的统一容错解析。

LLM 返回的"JSON"现实中常见五类问题（按出现频率）：
1. markdown 代码围栏包裹（```json ... ```）
2. 前后混入说明文字（"好的，以下是……{...}……希望有帮助"）
3. max_tokens 截断导致括号/字符串未闭合
4. 非法转义：值内的引号写成 \\" 甚至 \\\\"（实测 deepseek 系高发）
5. 尾逗号、单引号、未加引号的键等宽松写法

本模块把五类问题收敛到一个解析管线，各服务不再各自维护
「去围栏 → json.loads → 正则提取 → 再 loads」的复制粘贴版本：

    strip_code_fence → json.loads(strict=False) → 括号配对截取
    → 截断修复 → json_repair 兜底 → 类型校验

失败统一抛 LLMJSONParseError（ValueError 子类），由调用方决定
映射成 UpstreamError 还是回退默认值。
"""
from __future__ import annotations

import json
from typing import Any

from app.core.logging import get_logger
from app.utils.text_chunking import fix_truncated_json

logger = get_logger("utils.llm_json")


class LLMJSONParseError(ValueError):
    """LLM 输出无法解析为 JSON 时抛出。"""


def strip_code_fence(text: str) -> str:
    """去掉 markdown 代码围栏（``` / ```json）与围栏内外的空白。"""
    raw = (text or "").strip()
    if not raw.startswith("```"):
        return raw
    lines = raw.split("\n")
    if lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _extract_bracket_span(text: str) -> str | None:
    """截取第一个未闭合括号到其配对括号之间的片段（字符串感知）。

    比正则 `\\{[\\s\\S]*\\}` 贪婪匹配更稳：后者遇到
    "说明文字……}……{...}" 会截进无关内容，这里只认第一个
    开括号的真正配对。返回 None 表示没有完整的括号结构。
    """
    open_ch, close_ch = "", ""
    for ch in text:
        if ch in "{[":
            open_ch, close_ch = ch, "}" if ch == "{" else "]"
            break
    if not open_ch:
        return None

    start = text.index(open_ch)
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _repair_with_json_repair(text: str) -> Any:
    """json_repair 兜底：处理非法转义/尾逗号/单引号等语法层损坏。

    惰性导入：库缺失时返回 None，让上层走"直接失败"路径，
    不影响其余管线。
    """
    try:
        from json_repair import repair_json
    except ImportError:
        logger.warning("json-repair 未安装，跳过兜底修复（pip install json-repair）")
        return None
    try:
        repaired = repair_json(text, return_objects=True)
    except Exception as exc:  # noqa: BLE001 库自身抛错不向上传染
        logger.warning("json_repair 兜底失败: %s", exc)
        return None
    # 纯垃圾文本时库返回 ""，视为解析失败
    if repaired is None or repaired == "":
        return None
    return repaired


def parse_llm_json(raw: str, *, expect: type | tuple[type, ...] | None = None) -> Any:
    """解析 LLM 输出中的 JSON，带完整容错管线。

    Args:
        raw: LLM 返回的原始文本（可含围栏、说明文字、语法瑕疵）
        expect: 期望类型（dict / list 或其元组），解析后校验；
                None 表示不校验类型

    Returns:
        解析后的 Python 对象

    Raises:
        LLMJSONParseError: 所有层级都失败，或类型不符
    """
    text = strip_code_fence(raw)
    if not text:
        raise LLMJSONParseError("LLM 返回空内容")

    candidates: list[str] = []
    if text[0] in "{[":
        candidates.append(text)

    span = _extract_bracket_span(text)
    if span:
        candidates.append(span)
        candidates.append(fix_truncated_json(span))

    errors: list[str] = []
    for candidate in candidates:
        try:
            data = json.loads(candidate, strict=False)
            break
        except (json.JSONDecodeError, ValueError) as exc:
            errors.append(str(exc))
    else:
        data = _repair_with_json_repair(span or text)
        if data is None:
            raise LLMJSONParseError(
                f"LLM 输出不是有效 JSON（截断内容: {errors[0][:120] if errors else 'empty'}）"
            )

    if expect is not None and not isinstance(data, expect):
        raise LLMJSONParseError(
            f"LLM 输出 JSON 类型不符：期望 {expect}，实际 {type(data).__name__}"
        )
    return data
