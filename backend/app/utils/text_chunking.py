"""文本分块工具。

借鉴 MiroFish 的设计：
- 在句子边界（。！？）处断开，而非硬切
- 块间有重叠，避免切缝处丢上下文
- 修复被截断的 LLM JSON 输出
"""

from __future__ import annotations

import json
import re


def split_text_into_chunks(
    text: str,
    chunk_size: int = 8000,
    overlap: int = 200,
) -> list[str]:
    """将文本在句子边界处分割成块。

    参考 MiroFish file_parser.split_text_into_chunks：
    - 在 。！？等句子结束符处断开
    - 块间有重叠字符，避免跨块信息丢失
    - 单句过长（超过 chunk_size*1.5）时在该句内部截断

    Args:
        text: 原始文本
        chunk_size: 每块目标字符数
        overlap: 相邻块的重叠字符数

    Returns:
        文本块列表
    """
    if len(text) <= chunk_size:
        return [text] if text.strip() else []

    chunks: list[str] = []
    start = 0

    while start < len(text):
        end = start + chunk_size

        if end < len(text):
            # 在句子边界处断开
            separators = ["。", "！", "？", ".\n", "!\n", "?\n", "\n\n"]
            best_pos = -1
            for sep in separators:
                pos = text[start:end].rfind(sep)
                # 只接受距离 chunk_size 不太远的断点（>30%的位置）
                if pos != -1 and pos > chunk_size * 0.3:
                    if pos > best_pos:
                        best_pos = pos
            if best_pos != -1:
                end = start + best_pos + 1

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)

        # 下一个块从重叠位置开始
        start = end - overlap if end < len(text) else len(text)

    return chunks


def fix_truncated_json(content: str) -> str:
    """修复被 max_tokens 限制截断的 LLM JSON 输出。

    参考 MiroFish SimulationConfigGenerator._fix_truncated_json：
    - 检查 finish_reason 为 'length' 时的截断场景
    - 补全未闭合的括号

    Args:
        content: LLM 返回的原始文本

    Returns:
        修复后的文本
    """
    if not content:
        return content

    content = content.strip()

    # 统计未闭合的括号
    open_braces = content.count("{") - content.count("}")
    open_brackets = content.count("[") - content.count("]")

    # 检查末尾是否在字符串中间
    # 如果结尾不是 }, ], " 之一，且不在括号内，可能被截断了
    if open_braces > 0 or open_brackets > 0:
        # 去掉末尾可能被截断的字符串（最后一个未闭合的引号之前的内容）
        last_quote = content.rfind('"')
        if last_quote > len(content) * 0.9:
            # 结尾附近有引号，可能是未闭合的字符串值
            # 安全的做法：补一个引号
            content = content.rstrip('"') + '"'

        # 补全括号
        content += "]" * open_brackets
        content += "}" * open_braces

    return content


def extract_and_parse_json(raw: str, *, fix_truncated: bool = True) -> dict:
    """从 LLM 输出中提取并解析 JSON，带截断修复。

    这是现有各处 `_extract_json_object` / `_extract_json` 的统一替代。
    整合了 markdown code block 去除、正则提取、截断修复三个步骤。

    Args:
        raw: LLM 返回的原始文本
        fix_truncated: 是否尝试修复截断的 JSON

    Returns:
        解析后的 dict

    Raises:
        json.JSONDecodeError: 无法解析时抛出
    """
    if not raw:
        raise json.JSONDecodeError("空内容", "", 0)

    raw = raw.strip()

    # 去除 markdown code block 包裹
    if raw.startswith("```"):
        lines = raw.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()

    # 尝试直接解析
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # 尝试正则提取
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            raise

        extracted = match.group(0)

        # 尝试修复截断
        if fix_truncated:
            extracted = fix_truncated_json(extracted)

        return json.loads(extracted)
