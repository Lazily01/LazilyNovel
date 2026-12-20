"""Entity aggregation endpoints."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import APIRouter, Query
from shared.exceptions import BadRequest, NotFound

from src.db import novel_store
from src.services import entity_aggregator
from src.services.alias_resolver import build_alias_map

router = APIRouter(prefix="/novels/{novel_id}/entities", tags=["entities"])


@router.get("")
async def list_entities(
    novel_id: str,
    type: str | None = Query(None, description="Filter by entity type: person/location/item/org/concept"),
):
    """Get all entities for a novel, optionally filtered by type."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    entities = await entity_aggregator.get_all_entities(novel_id)
    if type:
        entities = [e for e in entities if e.type == type]

    alias_map = await build_alias_map(novel_id)

    return {
        "entities": [e.model_dump() for e in entities],
        "alias_map": alias_map,
    }


@router.get("/persons")
async def list_persons(
    novel_id: str,
    chapter_start: int | None = Query(None, description="只返回在该章节及之后出场过的人物"),
    chapter_end: int | None = Query(None, description="只返回在该章节及之前出场过的人物"),
):
    """人物列表（人物页一级页面的数据源）。

    一次遍历全部 ChapterFacts 聚合每个人：出场章数、首次/最后出场、
    关系数、关联伏笔数、首次出场描述。不逐人调用 aggregate（避免 N 次全量加载）。
    chapter_start/chapter_end：只返回在该章节范围内出场过的人物。
    """
    from collections import defaultdict

    from src.services.entity_aggregator import _load_chapter_facts

    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    facts = await _load_chapter_facts(novel_id)
    alias_map = await build_alias_map(novel_id)
    total_chapters = novel.get("total_chapters") or 1
    # 角色分量分母用「已分析章数」：全书未分析完时，出场占比按已有事实算
    # （萧炎出场298/300章应是主角；若用全书1724章做分母会被稀释成配角）
    analyzed_chapters = max(sum(fact.chapter_id > 0 for fact in facts), 1)
    role_denominator = min(total_chapters, analyzed_chapters)

    chapters: dict[str, set[int]] = defaultdict(set)
    first_desc: dict[str, str] = {}
    relations: dict[str, set[str]] = defaultdict(set)
    foreshadow: dict[str, int] = defaultdict(int)
    aliases: dict[str, list[str]] = defaultdict(list)
    # 事件主语统计：主角=行动中心（发起大部分事件），出场率只能量重要度
    # （斗破实测：萧炎主语74%，药老出场45%但主语仅1%——药老是指导者非主角）
    event_subject: dict[str, int] = defaultdict(int)
    total_events = 0

    def canon(name: str) -> str:
        return alias_map.get(name, name)

    for fact in facts:
        ch = fact.chapter_id
        for char in fact.characters:
            cname = canon(char.name)
            chapters[cname].add(ch)
            if char.appearance and cname not in first_desc:
                first_desc[cname] = char.appearance
            for al in char.new_aliases:
                if al and al != cname:
                    aliases[cname].append(al)
        for rel in fact.relationships:
            a, b = canon(rel.person_a), canon(rel.person_b)
            if a != b:
                relations[a].add(b)
                relations[b].add(a)
        for fs in fact.foreshadowing:
            for r in fs.related:
                foreshadow[canon(r)] += 1
        for ev in fact.events:
            total_events += 1
            if ev.actor:
                event_subject[canon(ev.actor)] += 1

    # 保存全书出场数据用于统计（role/出场章数/首次最后出场都用全书口径，区间筛选只决定是否入选）
    all_chapters = dict(chapters)

    # 别名展示层过滤（通用，不依赖回灌存量数据）：
    # 1) 描述性称呼（小女友/完美情人/表哥）2) 别名=其他人的正式名（云宗主不能是萧炎别名）
    from src.extraction.post_validate import _DESCRIPTIVE_ALIAS_KEYWORDS

    all_person_names = set(all_chapters.keys())
    for name, al_list in aliases.items():
        cleaned = []
        for a in al_list:
            if any(kw in a for kw in _DESCRIPTIVE_ALIAS_KEYWORDS):
                continue
            if a in all_person_names and a != name:
                continue
            cleaned.append(a)
        aliases[name] = cleaned

    # 章节范围过滤：只保留在该范围内至少出场过一次的人物
    if chapter_start is not None or chapter_end is not None:
        lo = chapter_start if chapter_start is not None else 1
        hi = chapter_end if chapter_end is not None else 999999
        filtered_names = {
            name for name, ch_set in chapters.items()
            if any(lo <= c <= hi for c in ch_set)
        }
        chapters = {name: ch_set for name, ch_set in chapters.items() if name in filtered_names}

    from src.extraction.fact_validator import _is_generic_person
    from src.services.hallucination_filter import get_ungrounded_persons

    known_person_names = set(all_chapters.keys())
    seeded_persons = {
        canon(char.name)
        for fact in facts if fact.chapter_id == 0
        for char in fact.characters
    }
    filtered_persons = {
        name for name in chapters.keys()
        if _is_generic_person(name, genre=novel.get("genre"), known_names=known_person_names) is None
    }
    ungrounded = await get_ungrounded_persons(
        novel_id,
        [name for name in filtered_persons if name not in seeded_persons],
        alias_map,
    )
    filtered_persons -= ungrounded
    multi_char_persons = {name for name in filtered_persons if len(name) >= 2}

    persons = []
    for name in sorted(filtered_persons, key=lambda n: -len({ch for ch in all_chapters[n] if ch > 0})):
        if len(name) < 2 and not any(p.startswith(name) for p in multi_char_persons):
            continue
        text_chapters = {ch for ch in all_chapters[name] if ch > 0}
        total_appearances = len(text_chapters)
        first = min(text_chapters) if text_chapters else 0
        last = max(text_chapters) if text_chapters else 0
        # 角色分量（双信号）：
        # 主角 = 事件主语占比 ≥20%（行动中心，萧炎74%）；若无人达标，
        # 退化为出场率最高的角色（防群像/心理小说无明确主语的情况）。
        # 重要配角 = 出场 ≥15% 已分析章节；其余为配角。
        subject_ratio = event_subject.get(name, 0) / max(total_events, 1)
        ratio = total_appearances / role_denominator
        if subject_ratio >= 0.2:
            role = "main"
        elif ratio >= 0.15:
            role = "major"
        else:
            role = "minor"
        persons.append({
            "name": name,
            "role": role,
            "chapter_count": total_appearances,
            "first_chapter": first,
            "last_chapter": last,
            "relation_count": len(relations[name]),
            "foreshadow_count": foreshadow[name],
            "description": first_desc.get(name, ""),
            "aliases": sorted(set(aliases[name]))[:5],
        })

    # 兜底：若没有任何角色达到主角标准，出场率最高者记为主角
    if persons and not any(p["role"] == "main" for p in persons):
        persons[0]["role"] = "main"

    return {"persons": persons, "total_chapters": total_chapters}


@router.get("/{name}")
async def get_entity(
    novel_id: str,
    name: str,
    type: str | None = Query(None, description="Entity type hint: person/location/item/org"),
):
    """Get the full aggregated profile for a single entity.

    If `name` is an alias, it is automatically resolved to the canonical name.
    """
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    # Resolve alias to canonical name
    alias_map = await build_alias_map(novel_id)
    resolved_name = alias_map.get(name, name)

    # If type is provided, use it directly. Otherwise, detect from entity list.
    entity_type = type
    if not entity_type:
        entities = await entity_aggregator.get_all_entities(novel_id)
        for e in entities:
            if e.name == resolved_name:
                entity_type = e.type
                break

    if not entity_type:
        raise NotFound("实体不存在")

    if entity_type == "person":
        profile = await entity_aggregator.aggregate_person(novel_id, resolved_name)
    elif entity_type == "location":
        profile = await entity_aggregator.aggregate_location(novel_id, resolved_name)
    elif entity_type == "item":
        profile = await entity_aggregator.aggregate_item(novel_id, resolved_name)
    elif entity_type == "org":
        profile = await entity_aggregator.aggregate_org(novel_id, resolved_name)
    else:
        raise BadRequest(f"不支持的实体类型: {entity_type}")

    return profile.model_dump()
