"""Encyclopedia service: category stats, concept details, entity list with definitions."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.db import chapter_fact_store
from src.extraction.fact_validator import _is_generic_person
from src.services.entity_aggregator.chapter_facts import _load_chapter_facts


async def _load_facts_with_chapter_num(novel_id: str) -> list[dict]:
    """Load usable source versions with the current reader-facing chapter numbers."""
    return [{"chapter_id": fact.chapter_id, "fact": fact.model_dump()}
            for fact in await _load_chapter_facts(novel_id)]


async def _load_concept_overrides(
    novel_id: str,
) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """User concept edits, all keyed by the ORIGINAL extracted concept name.

    Returns (renames {old: new}, recategory {name: new_cat}, deleted {names}).
    Concepts bypass alias_map, so these overrides are applied directly at the
    encyclopedia read sites.
    """
    from src.db import entity_override_store

    overrides = await entity_override_store.load_overrides(novel_id)
    renames: dict[str, str] = {}
    recategory: dict[str, str] = {}
    deleted: set[str] = set()
    for ov in overrides:
        t = ov["override_type"]
        key = ov["override_key"]
        j = ov.get("override_json") or {}
        if t == "concept_rename" and j.get("to"):
            renames[key] = j["to"]
        elif t == "concept_recategory" and j.get("to"):
            recategory[key] = j["to"]
        elif t == "concept_delete":
            deleted.add(key)
    return renames, recategory, deleted


_ENC_TYPE_PRIORITY = {"person": 5, "org": 4, "location": 3, "item": 2, "concept": 1}


async def _collect_encyclopedia_state(
    novel_id: str,
) -> tuple[dict[tuple[str, str], dict], dict[tuple[str, str], set[int]]]:
    """Build canonical, grounded, cross-type-resolved entries shared by stats & list."""
    from collections import defaultdict

    from src.services.alias_resolver import build_alias_map
    from src.services.org_alias_resolver import build_org_alias_map

    facts = await _load_facts_with_chapter_num(novel_id)
    try:
        alias_map = await build_alias_map(novel_id)
    except Exception:
        alias_map = {}
    try:
        org_alias_map = await build_org_alias_map(novel_id)
    except Exception:
        org_alias_map = {}
    c_renames, c_recat, c_deleted = await _load_concept_overrides(novel_id)

    person_names_and_aliases: set[str] = set()
    known_person_names: set[str] = set()
    seeded_persons: set[str] = set()
    for fact_row in facts:
        cid = fact_row["fact"].get("chapter_id", 0)
        for ch in fact_row["fact"].get("characters", []):
            raw_n = (ch.get("name") or "").strip()
            if raw_n:
                canon_n = alias_map.get(raw_n, raw_n)
                person_names_and_aliases.add(raw_n)
                person_names_and_aliases.add(canon_n)
                known_person_names.add(raw_n)
                known_person_names.add(canon_n)
                if cid == 0:
                    seeded_persons.add(canon_n)
            for a in ch.get("new_aliases") or []:
                if isinstance(a, str) and a.strip():
                    person_names_and_aliases.add(a.strip())
                    known_person_names.add(a.strip())
    for a, c in alias_map.items():
        if c in person_names_and_aliases:
            person_names_and_aliases.add(a)

    entries: dict[tuple[str, str], dict] = {}
    entry_chapters: dict[tuple[str, str], set[int]] = defaultdict(set)

    for fact_row in facts:
        fact = fact_row["fact"]
        chapter_id = fact.get("chapter_id", 0)

        for ch in fact.get("characters", []):
            raw_name = (ch.get("name") or "").strip()
            if not raw_name:
                continue
            name = alias_map.get(raw_name, raw_name)
            if _is_generic_person(name, known_names=known_person_names) is not None:
                continue
            key = (name, "person")
            entry_chapters[key].add(chapter_id)
            if key not in entries:
                entries[key] = {
                    "name": name,
                    "type": "person",
                    "category": "person",
                    "definition": "",
                    "first_chapter": chapter_id,
                }
            if not entries[key]["definition"]:
                parts = []
                if ch.get("appearance"):
                    parts.append(ch["appearance"][:50])
                if ch.get("abilities_gained"):
                    for ab in ch["abilities_gained"][:2]:
                        parts.append(f"{ab.get('dimension', '')}: {ab.get('name', '')}")
                entries[key]["definition"] = " | ".join(parts)

        for loc in fact.get("locations", []):
            name = (loc.get("name") or "").strip()
            if not name:
                continue
            name = alias_map.get(name, name)
            key = (name, "location")
            entry_chapters[key].add(chapter_id)
            if key not in entries:
                entries[key] = {
                    "name": name,
                    "type": "location",
                    "category": "location",
                    "definition": loc.get("description", "") or loc.get("type", ""),
                    "first_chapter": chapter_id,
                    "parent": loc.get("parent"),
                }

        for ie in fact.get("item_events", []):
            name = (ie.get("item_name") or "").strip()
            if not name:
                continue
            name = alias_map.get(name, name)
            key = (name, "item")
            entry_chapters[key].add(chapter_id)
            if key not in entries:
                entries[key] = {
                    "name": name,
                    "type": "item",
                    "category": "item",
                    "definition": f"{ie.get('item_type') or ''} - {(ie.get('description') or '')[:50]}",
                    "first_chapter": chapter_id,
                }

        for oe in fact.get("org_events", []):
            name = (oe.get("org_name") or "").strip()
            if not name:
                continue
            name = alias_map.get(name, name)
            name = org_alias_map.get(name, name)
            key = (name, "org")
            entry_chapters[key].add(chapter_id)
            if key not in entries:
                entries[key] = {
                    "name": name,
                    "type": "org",
                    "category": "org",
                    "definition": oe.get("org_type", "") or "",
                    "first_chapter": chapter_id,
                }

        for nc in fact.get("new_concepts", []):
            orig = (nc.get("name") or "").strip()
            cat = nc.get("category", "其他")
            if not orig or orig in c_deleted or orig in person_names_and_aliases:
                continue
            edited = orig in c_renames or orig in c_recat
            cat = c_recat.get(orig, cat)
            name = c_renames.get(orig, orig)
            key = (name, "concept")
            entry_chapters[key].add(chapter_id)
            new_def = (nc.get("definition") or "")[:100]
            if key not in entries:
                entries[key] = {
                    "name": name,
                    "type": "concept",
                    "category": cat,
                    "definition": new_def,
                    "first_chapter": chapter_id,
                    "edited": edited,
                }
            elif len(new_def) > len(entries[key]["definition"]):
                entries[key]["definition"] = new_def
                entries[key]["category"] = cat

    # Hallucination guard (issue #30): drop person entries that never appear in text
    try:
        from src.services.hallucination_filter import get_ungrounded_persons

        person_candidates = [
            name for (name, etype) in entries if etype == "person" and name not in seeded_persons
        ]
        ungrounded = await get_ungrounded_persons(novel_id, person_candidates, alias_map)
        for name in ungrounded:
            entries.pop((name, "person"), None)
            entry_chapters.pop((name, "person"), None)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning("hallucination guard failed in encyclopedia: %s", e)

    # Cross-type voting & single-character guard — matches entity_list.get_all_entities
    name_type_votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for (name, etype), chs in entry_chapters.items():
        name_type_votes[name][etype] = sum(chapter > 0 for chapter in chs)
    winning_type: dict[str, str] = {}
    for name, type_votes in name_type_votes.items():
        if len(type_votes) > 1:
            winning_type[name] = max(
                type_votes.items(),
                key=lambda x: (x[1], _ENC_TYPE_PRIORITY.get(x[0], 0)),
            )[0]

    surviving_persons = {
        name for (name, etype) in entries
        if etype == "person" and (name not in winning_type or winning_type[name] == "person")
    }
    multi_char_persons = {name for name in surviving_persons if len(name) >= 2}

    filtered_entries: dict[tuple[str, str], dict] = {}
    filtered_chapters: dict[tuple[str, str], set[int]] = {}
    for (name, etype), entry in entries.items():
        if name in winning_type and etype != winning_type[name]:
            continue
        if len(name) < 2:
            if etype != "person":
                continue
            if not any(p.startswith(name) for p in multi_char_persons):
                continue
        filtered_entries[(name, etype)] = entry
        filtered_chapters[(name, etype)] = entry_chapters[(name, etype)]

    return filtered_entries, filtered_chapters


async def get_category_stats(novel_id: str) -> dict:
    """Get entity/concept counts by category."""
    entries, _ = await _collect_encyclopedia_state(novel_id)
    counts = {"person": 0, "location": 0, "item": 0, "org": 0, "concept": 0}
    concept_categories: dict[str, int] = {}
    for (_name, etype), entry in entries.items():
        if etype in counts:
            counts[etype] += 1
        if etype == "concept":
            cat = entry.get("category", "其他")
            concept_categories[cat] = concept_categories.get(cat, 0) + 1
    return {
        "total": sum(counts.values()),
        **counts,
        "concept_categories": dict(sorted(concept_categories.items())),
    }


async def get_encyclopedia_entries(
    novel_id: str,
    category: str | None = None,
    sort_by: str = "name",
    chapter_start: int | None = None,
    chapter_end: int | None = None,
) -> list[dict]:
    """Get entity/concept entries for encyclopedia listing.

    chapter_start/chapter_end: 只返回在指定章节范围内出场过的实体（含范围判断）。
    """
    all_entries, entry_chapters = await _collect_encyclopedia_state(novel_id)

    # 分类过滤：person/location/item/org/concept 或 concept 子类
    entries: dict[tuple[str, str], dict] = {}
    for (name, etype), entry in all_entries.items():
        if category is None or etype == category:
            entries[(name, etype)] = dict(entry)
        elif category not in ("person", "location", "item", "org", "concept") and etype == "concept" and entry.get("category") == category:
            entries[(name, etype)] = dict(entry)

    # 章节范围过滤：实体必须在该范围内至少出场过一次
    if chapter_start is not None or chapter_end is not None:
        lo = chapter_start if chapter_start is not None else 1
        hi = chapter_end if chapter_end is not None else 999999
        for key in list(entries.keys()):
            chs = entry_chapters.get(key, set())
            if not any(lo <= c <= hi for c in chs):
                entries.pop(key, None)

    # Inject chapter_count and variant hints into every entry
    from src.extraction.fact_validator import get_name_variant_hint
    for (name, etype), entry in entries.items():
        text_chapters = {chapter for chapter in entry_chapters.get((name, etype), set()) if chapter > 0}
        entry["chapter_count"] = len(text_chapters)
        entry["first_chapter"] = min(text_chapters) if text_chapters else 0
        entry["last_chapter"] = max(text_chapters) if text_chapters else 0
        hint = get_name_variant_hint(name)
        if hint:
            entry["variant_hint"] = hint

    result = list(entries.values())

    # Load WorldStructure for tier/icon enrichment and hierarchy sort
    from src.db import world_structure_store
    ws = await world_structure_store.load(novel_id)

    # Enrich location entries with tier and icon (fallback to genre-aware inferred type)
    from src.extraction.fact_validator._functions import _infer_type_from_name
    tiers = (ws.location_tiers or {}) if ws else {}
    icons = (ws.location_icons or {}) if ws else {}
    genre_hint = ws.novel_genre_hint if ws else None
    if not genre_hint:
        try:
            from src.db import novel_store
            novel_meta = await novel_store.get_novel(novel_id)
            genre_hint = novel_meta.get("genre") if isinstance(novel_meta, dict) else None
        except Exception:
            genre_hint = None
    for entry in result:
        if entry.get("type") == "location":
            inferred = _infer_type_from_name(entry["name"], genre=genre_hint)
            entry["tier"] = tiers.get(entry["name"]) or (inferred if inferred != "区域" else "")
            entry["icon"] = icons.get(entry["name"], "")

    if sort_by == "hierarchy" and (category is None or category == "location"):
        # Override parents with authoritative WorldStructure data
        if ws and ws.location_parents:
            for entry in result:
                if entry.get("type") == "location":
                    auth_parent = ws.location_parents.get(entry["name"])
                    if auth_parent:
                        entry["parent"] = auth_parent
            # Inject virtual parent nodes from location_parents so
            # the tree structure matches WorldStructureEditor
            existing_names = {e["name"] for e in result if e.get("type") == "location"}
            parent_names = set(ws.location_parents.values())
            for vp in parent_names - existing_names:
                auth_parent = ws.location_parents.get(vp)
                tier = (ws.location_tiers or {}).get(vp, "")
                icon = (ws.location_icons or {}).get(vp, "")
                result.append({
                    "name": vp,
                    "type": "location",
                    "category": "location",
                    "definition": "",
                    "first_chapter": 0,
                    "chapter_count": 0,
                    "parent": auth_parent or "",
                    "tier": tier,
                    "icon": icon,
                    "virtual": True,
                })
        result = _sort_by_hierarchy(result)
    elif sort_by == "mentions":
        result.sort(key=lambda e: -e["chapter_count"])
    elif sort_by == "chapter":
        result.sort(key=lambda e: e["first_chapter"])
    else:
        result.sort(key=lambda e: e["name"])

    return result


def _sort_by_hierarchy(entries: list[dict]) -> list[dict]:
    """Sort entries by DFS tree order. Location entries get depth; others appended at end."""
    locations = [e for e in entries if e.get("type") == "location"]
    others = [e for e in entries if e.get("type") != "location"]

    # Build parent→children map
    name_set = {e["name"] for e in locations}
    children_map: dict[str, list[str]] = {}
    for e in locations:
        parent = e.get("parent")
        if parent and parent in name_set:
            children_map.setdefault(parent, []).append(e["name"])

    entry_map = {e["name"]: e for e in locations}

    # Identify roots: locations with no parent or parent not in the list
    roots = [
        e["name"] for e in locations
        if not e.get("parent") or e["parent"] not in name_set
    ]
    roots.sort(key=lambda n: entry_map[n]["name"])

    # DFS traversal
    result: list[dict] = []
    visited: set[str] = set()

    def dfs(name: str, depth: int) -> None:
        if name in visited:
            return
        visited.add(name)
        entry = entry_map[name].copy()
        entry["depth"] = depth
        result.append(entry)
        for child in sorted(children_map.get(name, []), key=lambda n: entry_map[n]["name"]):
            dfs(child, depth + 1)

    for root in roots:
        dfs(root, 0)

    # Add any locations not visited (disconnected from tree)
    for e in locations:
        if e["name"] not in visited:
            entry = e.copy()
            entry["depth"] = 0
            result.append(entry)

    # Append non-location entries at the end
    result.extend(others)
    return result


async def get_concept_detail(novel_id: str, name: str) -> dict | None:
    """Get full detail for a concept entry. `name` may be a user-renamed name."""
    facts = await _load_facts_with_chapter_num(novel_id)
    c_renames, c_recat, c_deleted = await _load_concept_overrides(novel_id)
    # `name` is the display name; resolve back to the original extracted name to
    # match against the facts (which store the original).
    reverse = {new: old for old, new in c_renames.items()}
    orig = reverse.get(name, name)
    if orig in c_deleted:
        return None
    display_name = c_renames.get(orig, orig)

    concept_info: dict | None = None
    excerpts: list[dict] = []
    related_concepts: set[str] = set()

    for fact_row in facts:
        fact = fact_row["fact"]
        chapter_id = fact.get("chapter_id", 0)

        for nc in fact.get("new_concepts", []):
            if nc.get("name") == orig:
                if concept_info is None:
                    concept_info = {
                        "name": display_name,
                        "category": c_recat.get(orig, nc.get("category", "其他")),
                        "definition": nc.get("definition", ""),
                        "first_chapter": chapter_id,
                        "edited": orig in c_renames or orig in c_recat,
                    }
                # Collect related concepts
                for rel in nc.get("related", []):
                    if rel and rel != orig:
                        related_concepts.add(rel)
                # Each chapter mention is an excerpt
                if nc.get("definition"):
                    excerpts.append({
                        "chapter": chapter_id,
                        "text": nc["definition"],
                    })

    if concept_info is None:
        return None

    concept_info["excerpts"] = excerpts[:5]
    concept_info["related_concepts"] = sorted(related_concepts)

    # Find related entities (who/where mentions this concept)
    related_entities: list[dict] = []
    for fact_row in facts:
        fact = fact_row["fact"]
        chapter_id = fact.get("chapter_id", 0)
        for evt in fact.get("events", []):
            summary = evt.get("summary", "")
            if orig in summary:
                for p in evt.get("participants", []):
                    related_entities.append({"name": p, "type": "person", "chapter": chapter_id})

    # Deduplicate
    seen: set[str] = set()
    unique_entities: list[dict] = []
    for e in related_entities:
        if e["name"] not in seen:
            seen.add(e["name"])
            unique_entities.append(e)
    concept_info["related_entities"] = unique_entities[:10]

    return concept_info


async def get_location_spatial_summary(novel_id: str, name: str) -> list[dict]:
    """Get spatial relationships involving a location, aggregated across chapters."""
    facts = await _load_facts_with_chapter_num(novel_id)

    # (source, target, relation_type, value) → set of chapter_ids
    agg: dict[tuple[str, str, str, str], set[int]] = {}

    for fact_row in facts:
        fact = fact_row["fact"]
        chapter_id = fact.get("chapter_id", 0)
        for sr in fact.get("spatial_relationships", []):
            source = sr.get("source", "")
            target = sr.get("target", "")
            if name not in (source, target):
                continue
            key = (source, target, sr.get("relation_type", ""), sr.get("value", ""))
            agg.setdefault(key, set()).add(chapter_id)

    result = []
    for (source, target, relation_type, value), chapters in agg.items():
        result.append({
            "source": source,
            "target": target,
            "relation_type": relation_type,
            "value": value,
            "chapters": sorted(chapters),
        })
    result.sort(key=lambda r: -len(r["chapters"]))
    return result


async def get_entity_scenes(novel_id: str, entity_name: str) -> list[dict]:
    """Get scenes involving an entity, capped at 30.

    数据来源与 ``/novels/{id}/scenes/{n}`` 端点同策略：**LLM 抽取优先 → 规则版回退**。
    2026-09-15 起分析主链路不再预抽场景（它只服务展示型页面，且是每章一次独立
    LLM 调用），所以未手动「用 AI 精修」过的章会走规则版 —— 两者字段完全相同
    （index/title/location/characters/summary/emotional_tone/character_roles），
    差别只在场景边界的判定方式。此前这里只读 LLM 列、无回退，改造后会空白。
    """
    scenes = await chapter_fact_store.get_all_scenes(novel_id)
    if not scenes:
        from src.services.scene_extractor import extract_all_scenes
        scenes = await extract_all_scenes(novel_id)

    result: list[dict] = []
    for scene in scenes:
        # Check if entity appears in characters, location, or summary
        characters = scene.get("characters", [])
        char_names = [c if isinstance(c, str) else c.get("name", "") for c in characters]
        location = scene.get("location", "")
        summary = scene.get("summary", "") or scene.get("description", "")

        if entity_name in char_names or entity_name == location or entity_name in summary:
            # Determine the entity's role in this scene
            role = "提及"
            if entity_name == location:
                role = "场所"
            elif entity_name in char_names:
                # Check character_roles for richer info
                for cr in scene.get("character_roles", []):
                    if cr.get("name") == entity_name:
                        role = cr.get("role", "配")
                        break
                else:
                    role = "出场"

            result.append({
                "chapter": scene.get("chapter", 0),
                "index": scene.get("index", 0),
                "title": scene.get("title", "") or scene.get("heading", ""),
                "location": location,
                "emotional_tone": scene.get("emotional_tone", ""),
                "summary": (summary or "")[:80],
                "role": role,
            })
            if len(result) >= 30:
                break

    return result


async def get_location_conflicts_summary(novel_id: str) -> dict[str, list[dict]]:
    """Get location conflicts grouped by location name."""
    from src.services.conflict_detector import _detect_location_conflicts
    facts = await _load_facts_with_chapter_num(novel_id)

    parsed: list[tuple[int, dict]] = []
    for fact_row in facts:
        chapter_id = fact_row["fact"].get("chapter_id", 0)
        parsed.append((chapter_id, fact_row["fact"]))

    conflicts = _detect_location_conflicts(parsed)

    result: dict[str, list[dict]] = {}
    for c in conflicts:
        entity = c.entity
        result.setdefault(entity, []).append({
            "type": c.type,
            "severity": c.severity,
            "description": c.description,
            "chapters": c.chapters,
        })

    return result
