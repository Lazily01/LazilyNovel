"""地点档案聚合（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import defaultdict
from src.extraction.character_locations import current_locations

from src.models.entity_profiles import LocationDescription, LocationEvent, LocationProfile, LocationVisitor
from src.services.alias_resolver import build_alias_map

from .cache import _cache_generation, _cache_get, _cache_set
from .chapter_facts import _load_chapter_facts
from .edit_markers import _apply_edit_markers


# ── Location Aggregation ──────────────────────────


async def _load_ws_parents(novel_id: str) -> dict[str, str]:
    """读层级重建管线的产出（`WorldStructure.location_parents`）。

    2026-09-19 结论：**「数据依赖」≠「代码依赖」**。
    - 产出这份数据的**计算**（geo_skills / map_layout_service / world_structure_agent
      / hierarchy_consolidator 等 ~1.6 万行，ADR-0002 冻结区）已被列为归档对象，
      **但截至 2026-09-19 尚未归档** —— 这些模块仍在库里、仍被 `pipeline.py` 逐章调用，
      归档方案与影响清单见 `docs/reviews/10-geo-archive-impact-inventory.md`（A 档）；
    - 无论那份计算在与不在，它算出的**数据**都仍在 `analyzer_world_structures` 表里
      （`structure_json` 内的 `location_parents`），本函数经 `db/world_structure_store`
      （**不在冻结区**，只是个薄 DB 读写层）取出。

    所以这条读取路径对「是否归档」是免疫的：
      · 现有书 —— 照旧拿到那套层级（数据还在表里，现库中 12/25 本书有）；
      · 没有该数据的书 —— ws 为空，自动退回抽取自带的结果（覆盖率 60~73%，是当前
        13/25 本书已在走的路径）。

    调用方按「ws 优先、抽取兜底」使用（见 `aggregate_location`）。读不到就返回空 dict。
    """
    try:
        from src.db import world_structure_store

        ws = await world_structure_store.load(novel_id)
        parents = getattr(ws, "location_parents", None) if ws else None
        return dict(parents) if parents else {}
    except Exception:
        return {}


async def aggregate_location(novel_id: str, location_name: str) -> LocationProfile:
    cache_key = (novel_id, "location", location_name)
    generation = _cache_generation(novel_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    facts = await _load_chapter_facts(novel_id)
    alias_map = await build_alias_map(novel_id)

    # Build the set of all names that resolve to this location
    name_set = {location_name}
    for alias, canonical in alias_map.items():
        if canonical == location_name:
            name_set.add(alias)

    location_type = ""
    parent: str | None = None
    children_set: set[str] = set()
    descriptions: list[LocationDescription] = []
    visitor_map: dict[str, list[int]] = defaultdict(list)
    events: list[LocationEvent] = []
    chapter_set: set[int] = set()

    for fact in facts:
        ch = fact.chapter_id

        for loc in fact.locations:
            loc_canonical = alias_map.get(loc.name, loc.name)
            if loc_canonical == location_name:
                chapter_set.add(ch)
                if not location_type and loc.type:
                    location_type = loc.type
                if loc.parent and not parent:
                    parent = alias_map.get(loc.parent, loc.parent)
                if loc.description:
                    descriptions.append(
                        LocationDescription(chapter=ch, description=loc.description)
                    )
            # Build parent-child: if this location is someone's parent
            parent_canonical = alias_map.get(loc.parent, loc.parent) if loc.parent else None
            if parent_canonical == location_name:
                children_set.add(loc_canonical)

        # Visitors: characters who were at this location
        for char in fact.characters:
            resolved_locs = {alias_map.get(l, l) for l in current_locations(char)}
            if location_name in resolved_locs:
                visitor_canonical = alias_map.get(char.name, char.name)
                visitor_map[visitor_canonical].append(ch)

        # Events at this location
        for ev in fact.events:
            ev_loc = alias_map.get(ev.location, ev.location) if ev.location else None
            if ev_loc == location_name:
                events.append(
                    LocationEvent(chapter=ch, summary=ev.summary, type=ev.type)
                )

    # 层级：**WorldStructure 的数据优先**（它是算法优化过的），没有才退回抽取结果。
    #
    # 2026-09-19 关键区分 —— 「**数据依赖**」vs「**代码依赖**」：
    # WorldStructure 的**计算**（geo_skills / map_layout_service 等 ~1.6 万行）已被列为
    # 归档对象（**尚未执行**），但它算出的**数据**（location_parents）在库里、由
    # `db/world_structure_store` 读取（该 store **不在冻结区**）。所以这条读取路径两条都不欠：
    #   · 现有书 —— 照旧拿到优化过的层级（数据还在）；
    #   · 新书 / 未跑过该管线的书 —— ws 为空，自动退回抽取自带的结果（覆盖率 60~73%）。
    # 这样"归档计算代码"不会让百科的地点层级退化。
    ws_parents = await _load_ws_parents(novel_id)
    if ws_parents:
        # 2026-09-19 改为「**抽取优先、ws 只补空缺**」（原为 ws 优先）。
        # 依据：实测 3 个样本里 ws 全错、抽取全对 ——
        #   书 96 胜利饭店：ws=五星桥（饭店在桥里）vs 抽取=城里 ✓
        #   书 69 别院：   ws=深城                vs 抽取=翡翠湾 ✓
        #   书 69 深城：   ws=翡翠湾（城市在湾里） vs 抽取=老城区 ✓
        # 未找到「ws 对、抽取错」的反例。ws 仍负责补空缺，覆盖率不降。
        if not parent:
            parent = ws_parents.get(location_name) or None
        children_set = children_set | {
            child for child, p in ws_parents.items() if p == location_name
        }

    resident_threshold = 3
    visitors = [
        LocationVisitor(
            name=name,
            chapters=chs,
            is_resident=len(chs) >= resident_threshold,
        )
        for name, chs in visitor_map.items()
    ]
    visitors.sort(key=lambda v: len(v.chapters), reverse=True)

    # siblings：与我有相同 parent 的地点。
    # 与 parent 保持**同源优先**：parent 取自 WorldStructure 时，siblings 也用它算（口径一致）；
    # 该数据缺失时（新书 / 库中无此书的 location_parents）退回从**抽取事实**反推 ——
    # 同层地点仍然有，只是少一次补全。这是当前 13/25 本书已在走的路径。
    siblings: list[str] = []
    if parent:
        # 与 parent 同源：parent 现在主要来自抽取，所以 siblings 也先按抽取算；
        # 抽不到（例如 parent 是 ws 补的空缺）再退回 ws 口径。
        if not siblings:
            siblings = sorted({
                alias_map.get(l.name, l.name)
                for fact in facts
                for l in fact.locations
                if l.parent
                and alias_map.get(l.parent, l.parent) == parent
                and alias_map.get(l.name, l.name) != location_name
            })
        if not siblings and ws_parents:
            siblings = sorted(
                child for child, p in ws_parents.items()
                if p == parent and child != location_name
            )

    profile = LocationProfile(
        name=location_name,
        location_type=location_type,
        parent=parent,
        children=sorted(children_set),
        siblings=siblings,
        descriptions=descriptions,
        visitors=visitors,
        events=events,
        stats={
            "chapter_count": len(chapter_set),
            "first_chapter": min(chapter_set) if chapter_set else 0,
            "visitor_count": len(visitors),
            "event_count": len(events),
        },
    )

    await _apply_edit_markers(profile, novel_id)
    _cache_set(cache_key, profile, generation=generation)
    return profile
