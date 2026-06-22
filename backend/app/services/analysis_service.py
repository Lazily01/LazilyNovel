"""
章节分析服务：时间线提取 + 情节脑图。
- 调用 LLM 从章节内容中提取结构化数据
- 解析 JSON 结果并校验
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.prompts import MINDMAP_SYSTEM_PROMPT, TIMELINE_SYSTEM_PROMPT
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.analysis_service")

TimelineEvent = dict[str, Any]
MindmapNode = dict[str, Any]


def _strip_markdown_block(raw: str) -> str:
    """去除 LLM 输出中可能的 markdown 代码块包裹。"""
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    return raw


def _extract_json_object(raw: str) -> dict:
    """从 LLM 输出中提取 JSON 对象，带截断修复。"""
    from app.utils.text_chunking import extract_and_parse_json
    return extract_and_parse_json(raw, fix_truncated=True)


# ─── 时间线 ────────────────────────────────────────
async def extract_timeline(
    chapters_content: list[dict],
    cfg: TextModelConfig,
) -> dict:
    """从多个章节内容中提取时间线。

    chapters_content: [{"chapter_index": 0, "title": "...", "content": "..."}]
    """
    if not chapters_content:
        raise BadRequest("没有章节内容可供分析")

    # 自适应截断：不限章数，但限制总字符数以适配 LLM 上下文
    from app.utils.chapter_truncate import smart_truncate_analysis

    truncated = smart_truncate_analysis(chapters_content)
    parts = []
    for ch in truncated:
        idx = ch.get("chapter_index", 0)
        title = ch.get("title", f"第{idx + 1}章")
        parts.append(f"【第{idx + 1}章 {title}】\n{ch['content']}")
    combined = "\n\n".join(parts)

    messages = [
        {"role": "system", "content": TIMELINE_SYSTEM_PROMPT},
        {"role": "user", "content": f"请从以下章节内容中提取时间线：\n\n{combined}"},
    ]

    raw = await complete_chat(messages, cfg, timeout=120, max_tokens=4096)
    if not raw:
        raise UpstreamError("时间线提取返回空内容，请稍后重试")

    result = _extract_json_object(raw)

    # 校验必要字段
    events = result.get("events", [])
    if not isinstance(events, list):
        events = []

    # 补全缺失字段 + 规范化类型
    # LLM 偶尔会把 chapter_index 输出为 [1, 2]（跨章事件）或 "第1章" 等非 int 形态。
    # 这里统一收口：数组取第一个、字符串提取数字、其它兜底为 0。
    for i, ev in enumerate(events):
        ev.setdefault("id", f"e{i + 1}")
        ev.setdefault("time_label", "")
        ev.setdefault("description", "")
        ev.setdefault("characters", [])
        ev["chapter_index"] = _coerce_chapter_index(ev.get("chapter_index", 0))
        # characters 偶尔也可能是 string 而不是 list
        if isinstance(ev["characters"], str):
            ev["characters"] = [ev["characters"]] if ev["characters"] else []
        elif not isinstance(ev["characters"], list):
            ev["characters"] = []

    return {
        "events": events,
        "time_span": str(result.get("time_span", "未知")),
    }


def _coerce_chapter_index(val) -> int:
    """把 LLM 输出的各种形态规范化为 int。

    接受：int / float / str(数字) / list（取第一个） / None / 其它 → 0
    """
    if val is None:
        return 0
    if isinstance(val, bool):  # bool 是 int 子类，要先排除
        return 0
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    if isinstance(val, list):
        # 跨章事件 [1, 2] → 取第一个
        return _coerce_chapter_index(val[0]) if val else 0
    if isinstance(val, str):
        # "第3章" / "3" / "chapter-1" → 抠数字
        import re as _re
        m = _re.search(r"\d+", val)
        return int(m.group()) if m else 0
    return 0


# ─── 情节脑图 ──────────────────────────────────────
async def extract_mindmap(
    chapters_content: list[dict],
    cfg: TextModelConfig,
) -> dict:
    """从多个章节内容中提取情节脑图。"""
    if not chapters_content:
        raise BadRequest("没有章节内容可供分析")

    from app.utils.chapter_truncate import smart_truncate_analysis

    truncated = smart_truncate_analysis(chapters_content)
    parts = []
    for ch in truncated:
        idx = ch.get("chapter_index", 0)
        title = ch.get("title", f"第{idx + 1}章")
        parts.append(f"【第{idx + 1}章 {title}】\n{ch['content']}")
    combined = "\n\n".join(parts)

    messages = [
        {"role": "system", "content": MINDMAP_SYSTEM_PROMPT},
        {"role": "user", "content": f"请从以下章节内容中提取情节脑图：\n\n{combined}"},
    ]

    raw = await complete_chat(messages, cfg, timeout=120, max_tokens=4096)
    if not raw:
        raise UpstreamError("情节脑图提取返回空内容，请稍后重试")

    result = _extract_json_object(raw)

    nodes = result.get("nodes", [])
    if not isinstance(nodes, list):
        nodes = []

    # 校验节点 + 规范化类型（同 timeline，防 LLM 输出 chapter_index 为数组/字符串）
    valid_types = {"foreshadow", "conflict", "turning_point", "motivation"}
    for i, node in enumerate(nodes):
        node.setdefault("id", f"m{i + 1}")
        if node.get("type") not in valid_types:
            node["type"] = "conflict"
        node.setdefault("label", "")
        node.setdefault("description", "")
        node.setdefault("characters", [])
        node["chapter_index"] = _coerce_chapter_index(node.get("chapter_index", 0))
        if isinstance(node["characters"], str):
            node["characters"] = [node["characters"]] if node["characters"] else []
        elif not isinstance(node["characters"], list):
            node["characters"] = []
        node.setdefault("connections", [])
        if not isinstance(node["connections"], list):
            node["connections"] = []

    return {
        "nodes": nodes,
        "summary": str(result.get("summary", "")),
    }
