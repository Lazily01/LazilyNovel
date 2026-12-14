from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import math
import re
from src.models.chapter_fact import ChapterFact, CharacterFact
from src.extraction.affect import merge_observations
_SEGMENT_THRESHOLD_2 = 7000   # >7000 chars -> split into 2 segments
_SEGMENT_THRESHOLD_3 = 12000  # >12000 chars -> split into 3 segments
def _split_chapter_text(text: str, max_segment_len: int | None = None) -> list[str]:
    """Split long chapter text into segments at paragraph boundaries.

    Every source character is retained; sparse breaks use bounded hard splits.
    """
    text_len = len(text)
    limit = max_segment_len or _SEGMENT_THRESHOLD_2
    if limit <= 0:
        raise ValueError("max_segment_len must be positive")
    if text_len <= min(_SEGMENT_THRESHOLD_2, limit):
        return [text]

    num_parts = max(3 if text_len > _SEGMENT_THRESHOLD_3 else 2,
                    math.ceil(text_len / limit))

    # Find paragraph break points (double newline or single newline)
    breaks: list[int] = []
    for i, ch in enumerate(text):
        if ch == "\n" and i > 0:
            breaks.append(i)

    if not breaks:
        # No paragraph breaks — split by character count
        seg_len = text_len // num_parts
        return [text[i * seg_len: (i + 1) * seg_len if i < num_parts - 1 else text_len]
                for i in range(num_parts)]

    # Pick break points closest to ideal split positions
    segments: list[str] = []
    prev = 0
    for part_idx in range(1, num_parts):
        ideal = text_len * part_idx // num_parts
        # Find the paragraph break closest to ideal position
        candidates = [b + 1 for b in breaks if prev < b + 1 <= prev + limit]
        best = min(candidates, key=lambda b: abs(b - ideal)) if candidates else min(ideal, prev + limit)
        segments.append(text[prev:best])
        prev = best
    # Sparse paragraph breaks can leave a large tail; retain every character.
    while text_len - prev > limit:
        segments.append(text[prev:prev + limit])
        prev += limit
    segments.append(text[prev:])

    return [s for s in segments if s]  # remove empty segments


def _merge_chapter_facts(
    facts: list[ChapterFact],
    novel_id: str,
    chapter_id: int,
) -> ChapterFact:
    """Merge multiple segment ChapterFacts into one, deduplicating entries."""
    if len(facts) == 1:
        return facts[0]

    # Characters: merge by name, combine aliases/locations/abilities
    char_map: dict[str, CharacterFact] = {}
    for fact in facts:
        for ch in fact.characters:
            if ch.name in char_map:
                existing = char_map[ch.name]
                # A later paragraph can be a flashback. Only later current states
                # supersede an established current state from an earlier segment.
                state = ch if ch.appearance and (
                    ch.appearance_frame == "current" or existing.appearance_frame != "current"
                ) else existing
                char_map[ch.name] = state.model_copy(update=dict(
                    name=ch.name,
                    new_aliases=list(dict.fromkeys(existing.new_aliases + ch.new_aliases)),
                    abilities_gained=existing.abilities_gained + ch.abilities_gained,
                    **merge_observations(existing, ch),
                    location_observations=(None if existing.location_observations is None and ch.location_observations is None
                                           else [*(existing.location_observations or []), *(ch.location_observations or [])]),
                    locations_in_chapter=list(dict.fromkeys(
                        existing.locations_in_chapter + ch.locations_in_chapter
                    )),
                ))
            else:
                char_map[ch.name] = ch

    present_characters = None
    if all(fact.present_characters is not None for fact in facts):
        present_characters = list(dict.fromkeys(
            name for fact in facts for name in (fact.present_characters or [])
        ))

    # Relationships: deduplicate by (person_a, person_b, relation_type)
    rel_seen: set[tuple[str, str, str]] = set()
    relationships = []
    for fact in facts:
        for rel in fact.relationships:
            key = (rel.person_a, rel.person_b, rel.relation_type)
            if key not in rel_seen:
                rel_seen.add(key)
                relationships.append(rel)

    # Locations: deduplicate by name, prefer entry with more info
    loc_map: dict[str, object] = {}
    for fact in facts:
        for loc in fact.locations:
            if loc.name not in loc_map:
                loc_map[loc.name] = loc
            elif loc.description and not loc_map[loc.name].description:
                loc_map[loc.name] = loc

    # Spatial relationships: deduplicate by (source, target, relation_type)
    sp_seen: set[tuple[str, str, str]] = set()
    spatial_relationships = []
    for fact in facts:
        for sr in fact.spatial_relationships:
            key = (sr.source, sr.target, sr.relation_type)
            if key not in sp_seen:
                sp_seen.add(key)
                spatial_relationships.append(sr)

    # Events: deduplicate by summary similarity (exact match)
    event_seen: set[str] = set()
    events = []
    for fact in facts:
        for ev in fact.events:
            if ev.summary not in event_seen:
                event_seen.add(ev.summary)
                events.append(ev)

    # Simple concatenation for item_events, org_events (rare duplicates)
    item_events = []
    for fact in facts:
        item_events.extend(fact.item_events)
    org_events = []
    for fact in facts:
        org_events.extend(fact.org_events)

    # New concepts: deduplicate by name
    concept_map: dict[str, object] = {}
    for fact in facts:
        for c in fact.new_concepts:
            if c.name not in concept_map or (c.definition and len(c.definition) > len(concept_map[c.name].definition)):
                concept_map[c.name] = c

    # Distinct source identities/questions must survive same-name segment merges,
    # while near-duplicate pending seeds / duplicate payoffs across segments merge cleanly.
    foreshadowing = _dedup_segment_foreshadowing(facts)

    scene_contexts = None
    if all(fact.scene_contexts is not None for fact in facts):
        scene_contexts = []
        seen_scenes = set()
        for fact in facts:
            for scene in fact.scene_contexts or []:
                key = json.dumps(scene.model_dump(), sort_keys=True, ensure_ascii=False)
                if key not in seen_scenes:
                    seen_scenes.add(key)
                    scene_contexts.append(scene)

    # World declarations: deduplicate by (type, key content)
    wd_seen: set[str] = set()
    world_declarations = []
    for fact in facts:
        for wd in fact.world_declarations:
            key = f"{wd.declaration_type}:{json.dumps(wd.content, sort_keys=True, ensure_ascii=False)}"
            if key not in wd_seen:
                wd_seen.add(key)
                world_declarations.append(wd)

    return ChapterFact(
        chapter_id=chapter_id,
        novel_id=novel_id,
        characters=list(char_map.values()),
        local_participants=[value for fact in facts for value in fact.local_participants],
        present_characters=present_characters,
        presence_review_needed=any(fact.presence_review_needed for fact in facts),
        scene_contexts=scene_contexts,
        relationships=relationships,
        locations=list(loc_map.values()),
        spatial_relationships=spatial_relationships,
        item_events=item_events,
        org_events=org_events,
        events=events,
        new_concepts=list(concept_map.values()),
        foreshadowing=foreshadowing,
        world_declarations=world_declarations,
    )


_FS_FILLER_RE = re.compile(r"(?:是否|还会|会不会|究竟|到底|为什么|怎么|将会|已经|[会去为到给家的了将把与和及？?])")


def _fs_core_text(name: str) -> str:
    """Normalize a foreshadowing title for near-duplicate segment comparison."""
    return _FS_FILLER_RE.sub("", (name or "").strip())


def _char_bigram_jaccard(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if len(a) < 2 or len(b) < 2:
        return 1.0 if a == b else 0.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    union = ga | gb
    return (len(ga & gb) / len(union)) if union else 0.0


def _dedup_segment_foreshadowing(facts: list[ChapterFact]) -> list:
    """Deduplicate identical payoffs and near-identical same-chapter pending seeds."""
    fs_map: dict[tuple, object] = {}
    for fact in facts:
        for fs in fact.foreshadowing:
            key = (fs.payoff_of or fs.canonical_id, fs.name, fs.status,
                   fs.content, fs.seed_evidence, fs.payoff_evidence, fs.resolution)
            fs_map.setdefault(key, fs)

    deduped = []
    for fs in fs_map.values():
        merged = False
        for idx, existing in enumerate(deduped):
            # 同一目标伏笔在同一章多段都被标为 paid_off 时保留证据更完整者
            same_payoff = bool(fs.payoff_of and existing.payoff_of == fs.payoff_of and fs.status == existing.status == "paid_off")
            # 同章新埋悬念若仅差介词/虚词（如 "一乐是否会去何小勇家喊魂" vs "一乐是否会去为何小勇喊魂"）则合并
            both_new_pending = (
                fs.status == existing.status == "pending"
                and not fs.payoff_of and not existing.payoff_of
                and not fs.canonical_id and not existing.canonical_id
            )
            near_dup = False
            if both_new_pending:
                c1, c2 = _fs_core_text(fs.name), _fs_core_text(existing.name)
                if c1 and c2 and (c1 == c2 or (min(len(c1), len(c2)) >= 5 and _char_bigram_jaccard(c1, c2) >= 0.72)):
                    near_dup = True
            if same_payoff or near_dup:
                merged_related = list(dict.fromkeys([*(existing.related or []), *(fs.related or [])]))
                pick_new = (
                    (bool(fs.payoff_reviewed) and not existing.payoff_reviewed)
                    or len(fs.content or "") + len(fs.resolution or "") > len(existing.content or "") + len(existing.resolution or "")
                )
                winner = fs if pick_new else existing
                loser = existing if pick_new else fs
                updates: dict = {"related": merged_related}
                if not winner.seed_evidence and loser.seed_evidence:
                    updates["seed_evidence"] = loser.seed_evidence
                if not winner.payoff_evidence and loser.payoff_evidence:
                    updates["payoff_evidence"] = loser.payoff_evidence
                deduped[idx] = winner.model_copy(update=updates)
                merged = True
                break
        if not merged:
            deduped.append(fs)
    return deduped


# Genre-specific context injected into the extraction system prompt.
# Helps the LLM understand domain-specific naming patterns.
def _normalize_field_names(data: dict) -> None:
    """Fix common LLM field name variants in-place before Pydantic validation.

    LLMs sometimes use shorter field names (e.g. 'name' instead of 'item_name')
    or return non-dict items in array fields. This normalizes them.
    """
    # Array fields that must contain dicts
    array_fields = (
        "characters", "relationships", "locations", "item_events",
        "org_events", "events", "spatial_relationships", "new_concepts",
    )
    for field in array_fields:
        if field in data and isinstance(data[field], list):
            # Filter out non-dict items (strings, nulls, etc.)
            data[field] = [item for item in data[field] if isinstance(item, dict)]

    # item_events: LLM may use 'name'/'type' instead of 'item_name'/'item_type'
    for item in data.get("item_events", []):
        if "item_name" not in item and "name" in item:
            item["item_name"] = item.pop("name")
        if "item_type" not in item and "type" in item:
            item["item_type"] = item.pop("type")

    # org_events: LLM may use 'name'/'type' instead of 'org_name'/'org_type'
    for item in data.get("org_events", []):
        if "org_name" not in item and "name" in item:
            item["org_name"] = item.pop("name")
        if "org_type" not in item and "type" in item:
            item["org_type"] = item.pop("type")
