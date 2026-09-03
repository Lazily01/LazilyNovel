
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import defaultdict


from src.services.alias_resolver import build_alias_map

logger = logging.getLogger(__name__)
from .graph import _is_org_type, _load_facts_in_range


async def get_factions_data(
    novel_id: str, chapter_start: int, chapter_end: int
) -> dict:
    facts = await _load_facts_in_range(novel_id, chapter_start, chapter_end)
    alias_map = await build_alias_map(novel_id)

    # org_name -> {name, type}
    org_info: dict[str, dict] = {}
    # org_name -> {person_name -> {person, role, status}}
    org_members: dict[str, dict[str, dict]] = defaultdict(dict)
    org_relations: list[dict] = []

    # ── Source 1: org_events (explicit membership changes) ──
    for fact in facts:
        ch = fact.chapter_id

        for oe in fact.org_events:
            org_name = alias_map.get(oe.org_name, oe.org_name)
            if org_name not in org_info:
                org_info[org_name] = {"name": org_name, "type": oe.org_type}

            if oe.member:
                member = alias_map.get(oe.member, oe.member)
                existing = org_members[org_name].get(member)
                # Keep the latest action; prefer explicit role over None
                if existing is None or oe.role:
                    org_members[org_name][member] = {
                        "person": member,
                        "role": oe.role or (existing["role"] if existing else ""),
                        "status": oe.action,
                    }

            if oe.org_relation:
                other = alias_map.get(oe.org_relation.other_org, oe.org_relation.other_org)
                org_relations.append({
                    "source": org_name,
                    "target": other,
                    "type": oe.org_relation.type,
                    "chapter": ch,
                })
                # Ensure the related org is also tracked
                if other not in org_info:
                    org_info[other] = {
                        "name": other,
                        "type": "组织",
                    }

    # ── Source 2: locations with org-like types ──
    # Many sects/factions appear as locations (type="门派"/"帮派" etc.)
    # Characters visiting these locations are associated as members.
    org_locations: set[str] = set()  # canonical location names that are orgs
    for fact in facts:
        for loc in fact.locations:
            loc_canonical = alias_map.get(loc.name, loc.name)
            if _is_org_type(loc.type) and loc_canonical not in org_info:
                org_info[loc_canonical] = {"name": loc_canonical, "type": loc.type}
            if _is_org_type(loc.type):
                org_locations.add(loc_canonical)

    # ── Source 3: characters at org-locations ──
    for fact in facts:
        for char in fact.characters:
            char_canonical = alias_map.get(char.name, char.name)
            for loc_name in char.locations_in_chapter:
                loc_canonical = alias_map.get(loc_name, loc_name)
                if loc_canonical in org_locations:
                    if char_canonical not in org_members[loc_canonical]:
                        org_members[loc_canonical][char_canonical] = {
                            "person": char_canonical,
                            "role": "",
                            "status": "出现",
                        }

    # ── Source 4: new_concepts about org systems ──
    for fact in facts:
        for concept in fact.new_concepts:
            cat = concept.category
            if _is_org_type(cat) and concept.name not in org_info:
                org_info[concept.name] = {"name": concept.name, "type": cat}

    # Build output
    orgs = [
        {
            "id": name,
            "name": name,
            "type": info["type"],
            "member_count": len(org_members.get(name, {})),
        }
        for name, info in org_info.items()
    ]
    orgs.sort(key=lambda o: -o["member_count"])

    members = {
        org: list(members_map.values())
        for org, members_map in org_members.items()
    }

    return {"orgs": orgs, "relations": org_relations, "members": members}
