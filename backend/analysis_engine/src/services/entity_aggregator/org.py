"""组织档案聚合（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.entity_profiles import OrgMemberEvent, OrgProfile, OrgRelationEntry
from src.services.alias_resolver import build_alias_map

from .cache import _cache_generation, _cache_get, _cache_set
from .chapter_facts import _load_chapter_facts
from .edit_markers import _apply_edit_markers


# ── Organization Aggregation ──────────────────────


async def aggregate_org(novel_id: str, org_name: str) -> OrgProfile:
    cache_key = (novel_id, "org", org_name)
    generation = _cache_generation(novel_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    facts = await _load_chapter_facts(novel_id)
    alias_map = await build_alias_map(novel_id)

    # Build the set of all names that resolve to this org
    name_set = {org_name}
    for alias, canonical in alias_map.items():
        if canonical == org_name:
            name_set.add(alias)

    org_type = ""
    member_events: list[OrgMemberEvent] = []
    org_relations: list[OrgRelationEntry] = []
    chapter_set: set[int] = set()

    for fact in facts:
        ch = fact.chapter_id

        for oe in fact.org_events:
            oe_canonical = alias_map.get(oe.org_name, oe.org_name)
            if oe_canonical == org_name:
                chapter_set.add(ch)
                if not org_type and oe.org_type:
                    org_type = oe.org_type
                if oe.member:
                    member_events.append(
                        OrgMemberEvent(
                            chapter=ch,
                            member=alias_map.get(oe.member, oe.member),
                            role=oe.role,
                            action=oe.action,
                            description=oe.description or "",
                        )
                    )
                if oe.org_relation:
                    org_relations.append(
                        OrgRelationEntry(
                            chapter=ch,
                            other_org=alias_map.get(oe.org_relation.other_org, oe.org_relation.other_org),
                            relation_type=oe.org_relation.type,
                        )
                    )

    profile = OrgProfile(
        name=org_name,
        org_type=org_type,
        member_events=member_events,
        org_relations=org_relations,
        stats={
            "chapter_count": len(chapter_set),
            "first_chapter": min(chapter_set) if chapter_set else 0,
            "member_event_count": len(member_events),
        },
    )

    await _apply_edit_markers(profile, novel_id)
    _cache_set(cache_key, profile, generation=generation)
    return profile

