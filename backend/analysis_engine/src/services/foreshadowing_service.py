"""伏笔聚合：从 ChapterFact 汇总全书伏笔，标注状态与章节跨度。

与 entity_aggregator 同源：按章读取 ChapterFact，按伏笔名聚合，
状态随章节演进（最新章节的状态为准），待回收的排最前、埋得越久越靠前。
"""

from __future__ import annotations

import logging

from src.services.entity_aggregator import _load_chapter_facts

logger = logging.getLogger(__name__)


async def get_foreshadowing_list(novel_id: str) -> list[dict]:
    """聚合全书伏笔，返回列表（待回收在前）。

    每条：{name, content, status, first_chapter, last_chapter, related, chapter_count}
    status: pending(待回收) / paid_off(已回收) / dropped(已废弃)
    """
    facts = await _load_chapter_facts(novel_id)
    if not facts:
        return []

    agg: dict[str, dict] = {}

    for fact in facts:
        ch = fact.chapter_id  # _load_chapter_facts 里 chapter_id 存的是 chapter_num
        for fs in fact.foreshadowing:
            name = (fs.name or "").strip()
            if not name:
                continue
            entry = agg.get(name)
            if entry is None:
                entry = {
                    "name": name,
                    "content": fs.content or "",
                    "status": fs.status or "pending",
                    "first_chapter": ch,
                    "last_chapter": ch,
                    "related": set(),
                    "chapter_count": 0,
                }
                agg[name] = entry

            # 状态随章节演进：以章节号最大的那次为准
            if ch >= entry["last_chapter"]:
                entry["status"] = fs.status or "pending"
                if fs.content:
                    entry["content"] = fs.content
            entry["first_chapter"] = min(entry["first_chapter"], ch)
            entry["last_chapter"] = max(entry["last_chapter"], ch)
            entry["chapter_count"] += 1
            for r in fs.related:
                if r:
                    entry["related"].add(r)

    result: list[dict] = []
    for e in agg.values():
        result.append({
            "name": e["name"],
            "content": e["content"],
            "status": e["status"],
            "first_chapter": e["first_chapter"],
            "last_chapter": e["last_chapter"],
            "related": sorted(e["related"]),
            "chapter_count": e["chapter_count"],
        })

    # 手动状态覆盖（写作侧作者判定）：analyzer_entity_overrides 里
    # override_type="foreshadowing_status" 的记录优先于自动提取的状态。
    from src.db import entity_override_store

    overrides = await entity_override_store.load_overrides(novel_id)
    manual = {}
    for o in overrides:
        if o.get("override_type") != "foreshadowing_status":
            continue
        status = (o.get("override_json") or {}).get("status")
        if status:
            manual[o.get("override_key") or ""] = status
    if manual:
        for item in result:
            if item["name"] in manual:
                item["status"] = manual[item["name"]]

    # 待回收排最前（最需要提醒），同状态埋得越久越靠前
    result.sort(key=lambda e: (0 if e["status"] == "pending" else 1, -e["last_chapter"]))
    return result
