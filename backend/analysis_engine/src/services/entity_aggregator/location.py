"""地点档案聚合（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import defaultdict

from src.models.entity_profiles import LocationDescription, LocationEvent, LocationProfile, LocationVisitor
from src.services.alias_resolver import build_alias_map

from .cache import _cache_get, _cache_set
from .chapter_facts import _load_chapter_facts
from .edit_markers import _apply_edit_markers


# ── Location Aggregation ──────────────────────────


async def aggregate_location(novel_id: str, location_name: str) -> LocationProfile:
    cache_key = (novel_id, "location", location_name)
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
            resolved_locs = {alias_map.get(l, l) for l in char.locations_in_chapter}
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

    # Override parent and children with authoritative WorldStructure data
    ws = None
    try:
        from src.db import world_structure_store
        ws = await world_structure_store.load(novel_id)
        if ws and ws.location_parents:
            authoritative = ws.location_parents.get(location_name)
            if authoritative:
                parent = authoritative
            # Collect children: all entries whose authoritative parent is this location
            ws_children = {
                child for child, p in ws.location_parents.items()
                if p == location_name
            }
            children_set = children_set | ws_children
    except Exception:
        pass  # WorldStructure not available, use fact-based data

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

    # Compute siblings: locations sharing the same parent
    siblings: list[str] = []
    if parent:
        try:
            if ws and ws.location_parents:
                siblings = sorted(
                    child for child, p in ws.location_parents.items()
                    if p == parent and child != location_name
                )
        except Exception:
            pass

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
    _cache_set(cache_key, profile)
    return profile


