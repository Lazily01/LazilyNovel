"""LLM 一致性检查：拿章节正文 + 已建立的世界状态，让 LLM 找叙述矛盾。

统一入口：设定页「冲突」tab 与（未来）写作页都走这里，按章节范围检查。
替代旧的规则检测（conflict_detector.py 那 6 条玄幻专属硬编码规则）。
"""

from __future__ import annotations

import json
import logging
import re

from src.infra.llm_client import get_llm_client
from src.services.entity_aggregator import _load_chapter_facts, get_all_entities
from src.services.foreshadowing_service import get_foreshadowing_list

logger = logging.getLogger(__name__)

MIN_CHECK_CHARS = 40
MAX_CHAPTER_TEXT = 8000

_CHECK_PROMPT = """你是一位严谨的小说编辑，正在检查一章正文与已有设定是否冲突。

【当前章节正文】
{chapter_text}

【已有设定 / 世界状态】
{world_state_text}

【任务】
请逐句对照「已有设定」检查正文，找出**与设定冲突**的句子。

冲突类型示例：
- 角色性格 / 身份 / 能力前后矛盾
- 伏笔被遗忘或重复展开
- 时间线 / 地点穿越
- 物品 / 规则不一致
- 其他重要事实矛盾

**严格按 JSON 数组格式输出**，不要任何额外说明：
[
  {{"sentence": "正文中冲突的原句", "issue": "冲突点说明", "evidence": "设定依据原文", "severity": "high"}}
]
severity 只能是 "high" / "medium" / "low"。
如果没有任何冲突，输出空数组：[]"""


def _strip_html(html: str) -> str:
    text = re.sub(r"</p\s*>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    import html as _html
    return _html.unescape(text).strip()


def _format_world_state(
    entities: list,
    foreshadowing: list[dict],
    events: list[dict],
    relationships: list[dict],
) -> str:
    lines: list[str] = []

    if entities:
        lines.append("# 角色 / 实体")
        for e in entities[:40]:
            lines.append(f"- {e.name}（{e.type}，出现 {e.chapter_count} 章）")

    if foreshadowing:
        lines.append("\n# 伏笔")
        for f in foreshadowing[:20]:
            status = {"pending": "待回收", "paid_off": "已回收", "dropped": "已废弃"}.get(f["status"], f["status"])
            lines.append(f"- {f['name']} [{status}]：{f['content'][:120]}")

    if relationships:
        lines.append("\n# 关系")
        for r in relationships[:20]:
            lines.append(f"- {r.get('person_a')} ↔ {r.get('person_b')}：{r.get('relation_type')}")

    if events:
        lines.append("\n# 关键事件")
        for ev in events[:20]:
            lines.append(f"- {ev.get('summary')}")

    return "\n".join(lines) if lines else "（暂无足够设定信息）"


async def load_world_state(novel_id: str) -> str:
    """聚合世界状态：实体 + 伏笔 + 事件 + 关系（一次加载，多章复用）。"""
    entities = await get_all_entities(novel_id)
    foreshadowing = await get_foreshadowing_list(novel_id)
    facts = await _load_chapter_facts(novel_id)

    events: list[dict] = []
    relationships: list[dict] = []
    for fact in facts:
        for ev in fact.events:
            events.append({"summary": ev.summary, "chapter": fact.chapter_id})
        for rel in fact.relationships:
            relationships.append({
                "person_a": rel.person_a,
                "person_b": rel.person_b,
                "relation_type": rel.relation_type,
            })

    return _format_world_state(entities, foreshadowing, events, relationships)


def _parse_findings(raw: str, chapter_text: str) -> list[dict]:
    if not raw:
        return []
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return []
    try:
        items = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []

    cleaned: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sentence = str(it.get("sentence", "")).strip()
        issue = str(it.get("issue", "")).strip()
        evidence = str(it.get("evidence", "")).strip()
        severity = str(it.get("severity", "medium")).strip().lower()
        if severity not in ("high", "medium", "low"):
            severity = "medium"
        if not sentence or not issue:
            continue
        # 过滤幻觉：原句必须在正文里
        if re.sub(r"\s+", "", sentence) not in re.sub(r"\s+", "", chapter_text):
            continue
        finding = {"sentence": sentence, "issue": issue, "severity": severity}
        if evidence:
            finding["evidence"] = evidence
        cleaned.append(finding)
    return cleaned


async def check_chapter_consistency(
    chapter_text: str,
    world_state: str,
) -> list[dict]:
    """检查一章正文与已建立设定的矛盾。返回 [{sentence, issue, severity, evidence}]。

    world_state 由调用方用 load_world_state() 加载一次后复用（批量检查省 LLM）。
    """
    text = _strip_html(chapter_text)
    if not text or len(text) < MIN_CHECK_CHARS:
        return []
    if len(text) > MAX_CHAPTER_TEXT:
        text = text[:MAX_CHAPTER_TEXT]

    if not world_state or world_state == "（暂无足够设定信息）":
        return []

    llm = get_llm_client()
    prompt = _CHECK_PROMPT.format(chapter_text=text, world_state_text=world_state)
    result, _usage = await llm.generate(
        system="你是严谨的小说编辑。",
        prompt=prompt,
        temperature=0.1,
        max_tokens=2048,
        timeout=120,
    )
    return _parse_findings(result, text)
