"""作品事实服务：写作侧统一读写 analysis_engine 的事实层（ChapterFact 聚合）。

Graphiti 知识图谱栈已移除。本模块把 analysis_engine 的聚合结果适配成
写作侧（routers/analysis.py、conversation_tools、memory_inject、routers/graph.py）
需要的形状：

- get_story_world_state → {characters, foreshadowing, conflicts, recent_events}
- get_all_characters / get_character_relationships / get_foreshadowing / search_graph
- start_fact_extraction / get_active_extraction / cancel_fact_extraction
  → 写作侧「记忆同步」按钮背后的分析任务

数据源：
- analyzer_chapter_facts（每章 ChapterFact，分析任务产出）
- analyzer_entity_overrides（用户手动修正：别名归并、伏笔状态）
- 聚合逻辑复用 src.services.entity_aggregator / foreshadowing_service

运行环境：analysis_engine 与主应用同进程，这里把 analysis_engine 根目录
挂到 sys.path 后直接 import src.*（与 src.db.main_app_bridge 反向 import app.* 对称）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

_READER_ROOT = Path(__file__).resolve().parent.parent.parent / "analysis_engine"
if str(_READER_ROOT) not in sys.path:
    sys.path.insert(0, str(_READER_ROOT))

from app.core.logging import get_logger  # noqa: E402

logger = get_logger("services.memory_facts")

_PUNCT_RE = re.compile(r"[，。！？、；：\s\n,.!?;:'\"(){}\[\]【】《》“”‘’]")


# ─── 内部工具 ────────────────────────────────────────


async def _load_chapter_facts(novel_id: str):
    """加载某作品的全部 ChapterFact（按章节号排序）。"""
    from src.services.entity_aggregator import _load_chapter_facts as load

    return await load(novel_id)


def _split_query_terms(query: str) -> list[str]:
    """查询串 → 关键词列表（中文按标点/空白切，保留 2 字以上片段）。"""
    parts = [p for p in _PUNCT_RE.split(query or "") if len(p) >= 2]
    if not parts:
        q = (query or "").strip()
        if q:
            parts = [q]
    return parts[:8]


def _person_summary(profile: dict) -> str:
    """PersonProfile dict → 一句话摘要（给记忆注入/对话工具用）。"""
    bits: list[str] = []
    exps = profile.get("experiences") or []
    if exps:
        bits.append(exps[-1].get("summary", "").strip())
    rels = profile.get("relations") or []
    for r in rels[:3]:
        other = r.get("other_person", "")
        stages = r.get("stages") or []
        rtype = stages[-1].get("relation_type", "") if stages else ""
        if other and rtype:
            bits.append(f"与{other}：{rtype}")
    aliases = [a.get("name", "") for a in (profile.get("aliases") or []) if a.get("name")]
    if aliases:
        bits.append(f"别名：{'、'.join(aliases[:4])}")
    return "；".join(b for b in bits if b)


# ─── 世界状态 ────────────────────────────────────────


async def get_story_world_state(story_id: int) -> dict:
    """聚合全书事实，返回写作侧消费的形状。

    characters: [{name, summary, attributes, properties}]
    foreshadowing: [{uuid, name, summary, attributes, properties, latest_status}]
    conflicts: [{fact}]
    recent_events: [{fact}]
    """
    novel_id = str(story_id)
    facts = await _load_chapter_facts(novel_id)

    people: dict[str, dict] = {}
    for fact in facts:
        for c in fact.characters:
            name = (c.name or "").strip()
            if not name:
                continue
            entry = people.setdefault(name, {
                "name": name,
                "summary": "",
                "abilities": [],
                "appearances": 0,
            })
            entry["appearances"] += 1
            for ab in c.abilities_gained:
                entry["abilities"].append(f"{ab.dimension or '能力'}：{ab.name}")
            if c.appearance:
                entry["summary"] = c.appearance.strip()

    characters = []
    for name, e in people.items():
        parts = []
        if e["summary"]:
            parts.append(e["summary"])
        if e["abilities"]:
            parts.append("；".join(e["abilities"][:3]))
        summary = "；".join(parts)
        attrs = {
            "role_type": "",
            "personality": "",
            "motivation": "",
            "current_state": e["summary"],
            "appearance_count": e["appearances"],
        }
        characters.append({
            "name": name,
            "summary": summary,
            "attributes": attrs,
            "properties": attrs,
        })

    from src.services.foreshadowing_service import get_foreshadowing_list

    fs_raw = await get_foreshadowing_list(novel_id)
    latest_chapter = max((f.chapter_id for f in facts), default=0)
    foreshadowing = []
    for f in fs_raw:
        attrs = {"status": f.get("status", "pending")}
        last_ch = f.get("last_chapter") or 0
        foreshadowing.append({
            "uuid": f.get("name", ""),
            "name": f.get("name", ""),
            "summary": f"第{f.get('first_chapter')}章埋下：{f.get('content') or f.get('name')}",
            "attributes": attrs,
            "properties": attrs,
            "latest_status": f.get("status", "pending"),
            "first_chapter": f.get("first_chapter"),
            "last_chapter": last_ch,
            # 年龄：距最新已分析章多久（记忆面板的色标用）
            "age_chapters": latest_chapter - last_ch if latest_chapter and last_ch else None,
        })

    conflicts: list[dict] = []
    recent_events: list[dict] = []
    for fact in facts:
        for rel in fact.relationships:
            if (rel.relation_type or "").strip() and "敌" in rel.relation_type or "冲突" in (rel.relation_type or ""):
                conflicts.append({
                    "fact": f"{rel.person_a}与{rel.person_b}：{rel.relation_type}"
                            + (f"（{rel.evidence[:60]}）" if rel.evidence else ""),
                })
        for ev in fact.events:
            recent_events.append({
                "fact": f"第{fact.chapter_id}章：{ev.summary}"
                        + (f"（{ev.location}）" if ev.location else ""),
            })

    recent_events.reverse()  # 最新在前
    return {
        "characters": characters,
        "foreshadowing": foreshadowing,
        "conflicts": conflicts[:10],
        "recent_events": recent_events[:10],
    }


async def get_all_characters(story_id: int) -> list[dict]:
    """全部人物实体（含外观摘要），供「从作品记忆发现角色」使用。

    形状兼容旧图谱接口：{uuid, name, labels, summary, attributes}。
    """
    world = await get_story_world_state(story_id)
    out = []
    for c in world.get("characters") or []:
        out.append({
            "uuid": c.get("name", ""),
            "name": c.get("name", ""),
            "labels": ["Character"],
            "summary": c.get("summary", ""),
            "attributes": c.get("attributes", {}) or {},
        })
    return out


async def get_character_relationships(story_id: int, name: str) -> list[dict]:
    """某人物的全部关系 → [{target_name, relation_type, fact}]。"""
    novel_id = str(story_id)
    from src.services.alias_resolver import build_alias_map
    from src.services.entity_aggregator import aggregate_person

    alias_map = await build_alias_map(novel_id)
    resolved = alias_map.get(name.strip(), name.strip())
    profile = await aggregate_person(novel_id, resolved)
    out = []
    for r in profile.relations:
        other = r.other_person
        stages = r.stages
        if not stages:
            continue
        latest = stages[-1]
        fact = f"{resolved}与{other}：{latest.relation_type}"
        if latest.evidence:
            fact += f"（{latest.evidence[:80]}）"
        out.append({
            "target_name": other,
            "relation_type": latest.relation_type,
            "fact": fact,
        })
    return out


async def get_character_profile(story_id: int, name: str) -> dict | None:
    """单个角色的聚合档案 → {name, summary, properties, relationships}。"""
    novel_id = str(story_id)
    from src.services.alias_resolver import build_alias_map
    from src.services.entity_aggregator import aggregate_person

    alias_map = await build_alias_map(novel_id)
    resolved = alias_map.get(name.strip(), name.strip())
    profile = await aggregate_person(novel_id, resolved)
    d = profile.model_dump()

    props = {"personality": "", "motivation": "", "current_state": "", "role_type": ""}
    exps = d.get("experiences") or []
    if exps:
        props["current_state"] = (exps[-1].get("summary") or "").strip()

    relationships = []
    for r in d.get("relations") or []:
        stages = r.get("stages") or []
        if not stages:
            continue
        latest = stages[-1]
        relationships.append({
            "target_name": r.get("other_person", ""),
            "relation_type": latest.get("relation_type", ""),
            "fact": f"{resolved}与{r.get('other_person', '')}：{latest.get('relation_type', '')}"
                    + (f"（{latest.get('evidence', '')[:80]}）" if latest.get("evidence") else ""),
        })

    return {
        "name": resolved,
        "summary": _person_summary(d),
        "properties": props,
        "attributes": props,
        "relationships": relationships,
    }


# ─── 伏笔 ───────────────────────────────────────────


async def get_foreshadowing(story_id: int) -> list[dict]:
    """伏笔列表（含手动状态覆盖）。形状兼容旧图谱接口。"""
    world = await get_story_world_state(story_id)
    return world.get("foreshadowing") or []


async def get_foreshadowing_transitions(story_id: int) -> list[dict]:
    """伏笔状态转移日志（分析侧无此概念，返回空保持接口稳定）。"""
    return []


async def set_foreshadowing_status_manual(story_id: int, uuid: str, status: str) -> dict:
    """作者手动判定伏笔状态：写入覆盖层，聚合时优先于自动状态。"""
    novel_id = str(story_id)
    from src.db import entity_override_store
    from src.services.entity_aggregator import invalidate_cache

    await entity_override_store.save_override(
        novel_id=novel_id,
        override_type="foreshadowing_status",
        override_key=uuid,
        override_json={"status": status},
    )
    invalidate_cache(novel_id)
    return {"ok": True, "old_status": None, "new_status": status}


# ─── 检索（文本匹配 ChapterFact，代替原语义检索） ────


async def search_graph(story_id: int, query: str, num_results: int = 20) -> dict:
    """在全书事实中做关键词匹配检索。

    返回 {nodes: [{name, summary, labels}], edges: [{fact}], episodes: [{name}]}，
    形状与原图谱检索兼容（memory_inject / conversation_tools 消费）。
    """
    novel_id = str(story_id)
    terms = _split_query_terms(query)
    if not terms:
        return {"nodes": [], "edges": [], "episodes": []}

    facts = await _load_chapter_facts(novel_id)

    def score(text: str) -> int:
        return sum(1 for t in terms if t in text)

    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    episodes: set[str] = set()

    for fact in facts:
        ch = fact.chapter_id
        for c in fact.characters:
            name = (c.name or "").strip()
            if not name:
                continue
            s = score(f"{name} {c.appearance or ''} {' '.join(a.name for a in c.abilities_gained)}")
            if s:
                nodes[name] = {"name": name, "summary": c.appearance or "", "labels": ["Character"], "_score": s}
        for rel in fact.relationships:
            text = f"{rel.person_a} {rel.person_b} {rel.relation_type} {rel.evidence or ''}"
            if score(text):
                edges.append({
                    "fact": f"{rel.person_a}与{rel.person_b}：{rel.relation_type}"
                            + (f"（{rel.evidence[:80]}）" if rel.evidence else ""),
                    "_score": score(text),
                })
        for ev in fact.events:
            text = f"{ev.summary} {ev.location or ''} {' '.join(ev.participants)}"
            if score(text):
                edges.append({"fact": f"第{ch}章：{ev.summary}", "_score": score(text)})
                episodes.add(f"第{ch}章")
        for fs in fact.foreshadowing:
            text = f"{fs.name} {fs.content}"
            if score(text):
                nodes[fs.name] = {
                    "name": fs.name,
                    "summary": fs.content or "",
                    "labels": ["Foreshadowing"],
                    "_score": score(text),
                }
                episodes.add(f"第{ch}章")
        for loc in fact.locations:
            text = f"{loc.name} {loc.description or ''}"
            if score(text):
                nodes[loc.name] = {"name": loc.name, "summary": loc.description or "", "labels": ["Location"], "_score": score(text)}

    sorted_nodes = sorted(nodes.values(), key=lambda n: -n["_score"])[:num_results]
    for n in sorted_nodes:
        n.pop("_score", None)
    sorted_edges = sorted(edges, key=lambda e: -e["_score"])[:num_results]
    for e in sorted_edges:
        e.pop("_score", None)

    return {
        "nodes": sorted_nodes,
        "edges": sorted_edges,
        "episodes": [{"name": ep} for ep in sorted(episodes)][:5],
    }


# ─── 记忆状态 / 同步任务 ─────────────────────────────


async def get_memory_status(story_id: int) -> dict:
    """记忆同步状态：基于分析任务与 ChapterFact 统计。"""
    novel_id = str(story_id)
    from src.db import chapter_store
    from src.services.entity_aggregator import get_all_entities
    from src.services.foreshadowing_service import get_foreshadowing_list

    chapters = await chapter_store.list_chapters(novel_id)
    synced = [
        c["chapter_num"]
        for c in chapters
        if c.get("analysis_status") == "completed"
    ]
    entities = await get_all_entities(novel_id)
    fs = await get_foreshadowing_list(novel_id)
    chars = sum(1 for e in entities if e.type == "person")

    return {
        "built": bool(synced),
        "character_count": chars,
        "foreshadowing_count": len(fs),
        "total_entities": len(entities),
        "edge_count": 0,  # 关系走人物档案，不再单独计边
        "synced_chapter_numbers": synced,
        "analyzing": bool(await _get_running_task(novel_id)),
    }


async def _get_running_task(novel_id: str) -> dict | None:
    from src.db import analysis_task_store

    return await analysis_task_store.get_running_task(novel_id)


async def start_fact_extraction(
    story_id: int,
    chapter_start: int | None = None,
    chapter_end: int | None = None,
    force: bool = False,
) -> tuple[str | None, str]:
    """启动事实抽取分析任务，返回 (task_id, error)。task_id 为 None 表示失败。"""
    novel_id = str(story_id)
    from src.db import chapter_store
    from src.services.analysis_service import get_analysis_service

    chapters = await chapter_store.list_chapters(novel_id)
    if not chapters:
        return None, "没有可分析的章节"
    start = chapter_start or 1
    end = chapter_end or max(c["chapter_num"] for c in chapters)
    if start > end:
        return None, "无效的章节范围"

    service = get_analysis_service()
    try:
        task_id = await service.start(novel_id, start, end, force=force)
    except ValueError as exc:
        return None, str(exc)
    return task_id, ""


async def get_active_extraction(story_id: int) -> dict | None:
    """当前进行中的分析任务 → {task_id, status, current_chapter, chapter_start, chapter_end}。"""
    task = await _get_running_task(str(story_id))
    if not task:
        return None
    return {
        "task_id": task["id"],
        "status": task["status"],
        "current_chapter": task.get("current_chapter") or 0,
        "chapter_start": task.get("chapter_start") or 0,
        "chapter_end": task.get("chapter_end") or 0,
    }


async def get_extraction_task(task_id: str) -> dict | None:
    from src.db import analysis_task_store

    return await analysis_task_store.get_task(task_id)


async def cancel_fact_extraction(task_id: str) -> bool:
    """取消分析任务。"""
    from src.services.analysis_service import get_analysis_service

    try:
        await get_analysis_service().cancel(task_id)
        return True
    except ValueError:
        return False
