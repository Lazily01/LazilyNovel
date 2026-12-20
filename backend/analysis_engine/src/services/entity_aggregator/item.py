"""物品档案聚合（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.entity_profiles import ItemFlowEntry, ItemProfile
from src.services.alias_resolver import build_alias_map
from src.services.alias_resolver.cleaning import build_item_alias_map

from .cache import _cache_generation, _cache_get, _cache_set
from .chapter_facts import _load_chapter_facts
from .edit_markers import _apply_edit_markers


# ── Item Aggregation ──────────────────────────────


async def aggregate_item(novel_id: str, item_name: str) -> ItemProfile:
    cache_key = (novel_id, "item", item_name)
    generation = _cache_generation(novel_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    facts = await _load_chapter_facts(novel_id)
    alias_map = await build_alias_map(novel_id)
    item_alias_map = build_item_alias_map(facts)

    # Build the set of all names that resolve to this item
    canonical_target = item_alias_map.get(item_name, item_name)
    name_set = {item_name, canonical_target}
    for alias, canonical in alias_map.items():
        if canonical == canonical_target:
            name_set.add(alias)

    item_type = ""
    flow: list[ItemFlowEntry] = []
    related_set: set[str] = set()
    chapter_set: set[int] = set()

    for fact in facts:
        ch = fact.chapter_id
        chapter_items_in_event: list[str] = []

        for ie in fact.item_events:
            ie_canonical = alias_map.get(ie.item_name, ie.item_name)
            ie_canonical = item_alias_map.get(ie_canonical, ie_canonical)
            if ie_canonical == canonical_target:
                chapter_set.add(ch)
                if not item_type and ie.item_type:
                    item_type = ie.item_type
                flow.append(
                    ItemFlowEntry(
                        chapter=ch,
                        action=ie.action,
                        actor=alias_map.get(ie.actor, ie.actor) if ie.actor else ie.actor,
                        recipient=alias_map.get(ie.recipient, ie.recipient) if ie.recipient else ie.recipient,
                        description=ie.description or "",
                    )
                )
            chapter_items_in_event.append(ie_canonical)

        # Related items: other items appearing in chapters where this item appears
        if ch in chapter_set:
            for other_name in chapter_items_in_event:
                if other_name != canonical_target:
                    related_set.add(other_name)

    profile = ItemProfile(
        name=item_name,
        item_type=item_type,
        flow=flow,
        related_items=sorted(related_set),
        stats={
            "chapter_count": len(chapter_set),
            "first_chapter": min(chapter_set) if chapter_set else 0,
            "flow_count": len(flow),
        },
    )

    await _apply_edit_markers(profile, novel_id)
    _cache_set(cache_key, profile, generation=generation)
    return profile

