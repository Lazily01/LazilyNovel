"""人物档案聚合（自 entity_aggregator 拆分，aggregate_person 拆为编排 + 三个纯函数）。"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import defaultdict

from src.models.entity_profiles import (
    AbilityEntry,
    AliasEntry,
    AppearanceEntry,
    ItemAssociation,
    PersonExperience,
    PersonProfile,
    RelationChain,
    RelationStage,
)
from src.services.alias_resolver import build_alias_map
from src.services.relation_utils import classify_relation_category, normalize_relation_type

from .cache import _cache_generation, _cache_get, _cache_set
from .chapter_facts import _load_chapter_facts
from .edit_markers import _apply_edit_markers

logger = logging.getLogger("src.services.entity_aggregator")

# Blood relations (family category) once established are not overridden.
_BLOOD_CATEGORIES = frozenset({"family", "intimate"})
_SPECIFIC_TYPES = {"结拜兄弟", "师兄弟", "师徒", "同门"}
_GENERIC_TYPES = {"上下级", "朋友", "同伙", "社交"}
_MIN_BLOOD_EVIDENCE = 3  # blood-lock needs ≥3 chapters to be reliable


def _alias_belongs(
    alias: str,
    person_name: str,
    alias_map: dict[str, str],
    other_canonicals: set[str],
    detached: set[str],
    canonical_blocklist: frozenset[str],
) -> bool:
    """An alias may not be listed under this person if alias resolution (or a
    user override) assigns it to a different canonical, the user split it away
    from this entity, it is itself another entity's canonical, or it is a
    generic pronoun/title. Nicknames absent from alias_map are still allowed."""
    if alias in canonical_blocklist:
        return False
    resolved = alias_map.get(alias)
    if resolved is not None and resolved != person_name:
        return False
    if alias != person_name and alias in other_canonicals:
        return False
    return alias not in detached


def _build_relation_chains(
    raw_relations: dict[str, list[tuple[int, str, str]]],
    person_name: str,
) -> list[RelationChain]:
    """Merge relation stages with blood-relation locking + frequency voting:
    Blood relations (family category) once established are not overridden.
    For non-blood relations, frequency voting picks the dominant type."""
    relation_chains: list[RelationChain] = []
    for other, raw_stages in raw_relations.items():
        # 1. Normalize all types and track frequencies
        type_counts: dict[str, int] = defaultdict(int)
        all_chapters: list[int] = []
        all_evidences: list[str] = []

        for ch, rtype, evidence in raw_stages:
            normalized = normalize_relation_type(rtype)
            type_counts[normalized] += 1
            all_chapters.append(ch)
            if evidence and evidence not in all_evidences:
                all_evidences.append(evidence)

        # 2. Pick final type: smart blood lock > specificity boost > frequency voting

        # Find the best blood/intimate type by frequency (not first-seen)
        blood_types = {t: c for t, c in type_counts.items()
                       if classify_relation_category(t) in _BLOOD_CATEGORIES}
        best_blood = max(blood_types.items(), key=lambda x: x[1]) if blood_types else None

        # "恋人"/"夫妻" can override weak blood types (宝玉↔黛玉: 兄妹1 vs 恋人58)
        intimate_types = {t: c for t, c in type_counts.items()
                         if classify_relation_category(t) == "intimate"}
        best_intimate = max(intimate_types.items(), key=lambda x: x[1]) if intimate_types else None

        if best_intimate and best_blood:
            # If intimate evidence overwhelms blood evidence (≥3x), prefer intimate
            if best_intimate[1] >= best_blood[1] * 3:
                best_blood = best_intimate

        if best_blood and best_blood[1] >= _MIN_BLOOD_EVIDENCE:
            chosen_type = best_blood[0]
            # Surname check: "兄弟"(blood) between different-surname characters
            # is almost certainly "结拜兄弟"(sworn)
            if chosen_type == "兄弟" and person_name and other:
                p_surname = person_name[0] if len(person_name) >= 2 else ""
                o_surname = other[0] if len(other) >= 2 else ""
                if p_surname and o_surname and p_surname != o_surname:
                    chosen_type = "结拜兄弟"
        elif best_blood:
            # Weak blood evidence (<3 chapters) — don't lock, fall through to
            # specificity boost / frequency voting (fixes 红孩儿↔行者 叔侄1 vs 敌对5)
            best_blood = None  # disable lock

        if not best_blood:
            # Check if a specific type exists with ≥2 chapters evidence
            specific_candidates = [
                (t, c) for t, c in type_counts.items()
                if t in _SPECIFIC_TYPES and c >= 1
            ]
            generic_winner = max(type_counts.items(), key=lambda x: x[1])
            if specific_candidates and generic_winner[0] in _GENERIC_TYPES:
                # Prefer the most frequent specific type
                chosen_type = max(specific_candidates, key=lambda x: x[1])[0]
            else:
                chosen_type = generic_winner[0]

        # 3. Build stages — keep consecutive stage merging for history,
        # but use chosen_type for category classification
        merged: list[RelationStage] = []
        for ch, rtype, evidence in raw_stages:
            normalized = normalize_relation_type(rtype)
            if merged and merged[-1].relation_type == normalized:
                merged[-1].chapters.append(ch)
                if evidence and evidence not in merged[-1].evidences:
                    merged[-1].evidences.append(evidence)
            else:
                merged.append(RelationStage(
                    chapters=[ch],
                    relation_type=normalized,
                    evidences=[evidence] if evidence else [],
                ))

        category = classify_relation_category(chosen_type)
        relation_chains.append(RelationChain(
            other_person=other, stages=merged, category=category,
        ))
    return relation_chains


def _merge_appearances(raw_appearances: list[tuple[int, str]]) -> list[AppearanceEntry]:
    """Merge duplicate appearances: group by description, collect chapters."""
    _appearance_map: dict[str, list[int]] = {}
    for ch, desc in raw_appearances:
        _appearance_map.setdefault(desc, []).append(ch)
    appearances = [
        AppearanceEntry(chapters=sorted(chs), description=desc)
        for desc, chs in _appearance_map.items()
    ]
    # Sort by earliest chapter
    appearances.sort(key=lambda a: a.chapters[0])
    return appearances


async def aggregate_person(
    novel_id: str, person_name: str, *, chapter_end: int | None = None, verified_only: bool = False,
) -> PersonProfile:
    cache_key = (novel_id, "person", person_name, chapter_end, True) if verified_only else (novel_id, "person", person_name, chapter_end)
    generation = _cache_generation(novel_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))
    alias_map = await build_alias_map(novel_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))
    from src.services.alias_resolver import get_detached_aliases
    from src.services.name_authority import CANONICAL_BLOCKLIST
    detached = get_detached_aliases(novel_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {})).get(person_name, set())
    # Names that are themselves a canonical entity — must not be folded in as
    # another entity's alias (e.g. 沙僧 mis-extracted as a 八戒 new_alias).
    other_canonicals = set(alias_map.values())

    # Build the set of all names that resolve to this person
    name_set = {person_name}
    for alias, canonical in alias_map.items():
        if canonical == person_name:
            name_set.add(alias)

    aliases: list[AliasEntry] = []
    seen_aliases: set[str] = set()
    # Collect raw appearances then merge duplicates after the loop
    _raw_appearances: list[tuple[int, str]] = []  # (chapter, description)
    abilities: list[AbilityEntry] = []
    # Collect raw relation entries, merge consecutive same-type stages after the loop
    _raw_relations: dict[str, list[tuple[int, str, str]]] = defaultdict(list)  # other -> [(ch, type, evidence)]
    items: list[ItemAssociation] = []
    experiences: list[PersonExperience] = []
    chapter_set: set[int] = set()

    # Pre-seed aliases from alias_map (names other than canonical)
    for alt_name in name_set:
        if alt_name != person_name and alt_name not in seen_aliases:
            seen_aliases.add(alt_name)
            aliases.append(AliasEntry(name=alt_name, first_chapter=0))

    for fact in facts:
        ch = fact.chapter_id

        # Characters
        for char in fact.characters:
            if char.name not in name_set:
                continue
            chapter_set.add(ch)

            # Update first_chapter for alias entries seeded from alias_map
            if char.name != person_name:
                for ae in aliases:
                    if ae.name == char.name and ae.first_chapter == 0:
                        ae.first_chapter = ch

            for alias in char.new_aliases:
                if alias == person_name or not _alias_belongs(
                    alias, person_name, alias_map, other_canonicals, detached, CANONICAL_BLOCKLIST,
                ):
                    continue
                if alias not in seen_aliases:
                    seen_aliases.add(alias)
                    aliases.append(AliasEntry(name=alias, first_chapter=ch))
                else:
                    # Backfill first_chapter for aliases pre-seeded from the
                    # alias map (they start at 0). Facts iterate in chapter
                    # order, so the first hit is the earliest appearance.
                    for ae in aliases:
                        if ae.name == alias and ae.first_chapter == 0:
                            ae.first_chapter = ch
                            break

            if char.appearance:
                _raw_appearances.append((ch, char.appearance))

            for ab in char.abilities_gained:
                abilities.append(
                    AbilityEntry(
                        chapter=ch,
                        dimension=ab.dimension,
                        name=ab.name,
                        description=ab.description,
                    )
                )

        # Relationships involving this person (any name in name_set)
        for rel in fact.relationships:
            a_resolved = alias_map.get(rel.person_a, rel.person_a)
            b_resolved = alias_map.get(rel.person_b, rel.person_b)
            if a_resolved == person_name:
                other = b_resolved
            elif b_resolved == person_name:
                other = a_resolved
            else:
                continue
            if other == person_name:
                continue  # skip self-relations caused by alias
            _raw_relations[other].append((ch, rel.relation_type, rel.evidence))

        # Item events involving this person
        for ie in fact.item_events:
            actor = alias_map.get(ie.actor, ie.actor) if ie.actor else ""
            recipient = alias_map.get(ie.recipient, ie.recipient) if ie.recipient else ""
            if actor == person_name or recipient == person_name:
                items.append(
                    ItemAssociation(
                        chapter=ch,
                        item_name=alias_map.get(ie.item_name, ie.item_name),
                        item_type=ie.item_type,
                        action=ie.action,
                        description=ie.description or "",
                    )
                )

        # Events involving this person
        for ev in fact.events:
            resolved_participants = {alias_map.get(p, p) for p in ev.participants}
            if person_name in resolved_participants:
                experiences.append(
                    PersonExperience(
                        chapter=ch,
                        summary=ev.summary,
                        type=ev.type,
                        location=ev.location,
                    )
                )

    relation_chains = _build_relation_chains(_raw_relations, person_name)
    appearances = _merge_appearances(_raw_appearances)
    text_chapters = {chapter for chapter in chapter_set if chapter > 0}

    profile = PersonProfile(
        name=person_name,
        aliases=aliases,
        appearances=appearances,
        abilities=abilities,
        relations=relation_chains,
        items=items,
        experiences=experiences,
        stats={
            "chapter_count": len(text_chapters),
            "first_chapter": min(text_chapters) if text_chapters else 0,
            "last_chapter": max(text_chapters) if text_chapters else 0,
            "relation_count": len(relation_chains),
        },
    )

    # ── Profile quality check (Phase 1: pure rules, genre-aware) ──
    from src.services.profile_quality_checker import check_person_profile
    # Get genre hint for genre-aware quality checks
    _genre = None
    try:
        from src.db import world_structure_store
        _ws = await world_structure_store.load(novel_id)
        if _ws:
            _genre = _ws.novel_genre_hint
    except Exception:
        pass
    quality_findings = check_person_profile(profile, alias_map, genre=_genre)
    if quality_findings:
        logger.info(
            "Profile quality: %d findings for %s (%s)",
            len(quality_findings), person_name,
            ", ".join(f.finding_type for f in quality_findings),
        )

    await _apply_edit_markers(profile, novel_id, chapter_end=chapter_end)
    _cache_set(cache_key, profile, generation=generation)
    return profile
