"""全实体去重列表（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import defaultdict

from src.models.entity_profiles import EntitySummary
from src.services.alias_resolver import build_alias_map
from src.services.alias_resolver.cleaning import build_item_alias_map
from src.services.org_alias_resolver import build_org_alias_map

from .chapter_facts import _load_chapter_facts

logger = logging.getLogger("src.services.entity_aggregator")

# ── Entity List ───────────────────────────────────


async def get_all_entities(
    novel_id: str, *, chapter_end: int | None = None, verified_only: bool = False,
) -> list[EntitySummary]:
    """Scan all ChapterFacts and return a deduplicated entity list.

    Uses alias_map to merge entities that are aliases of the same canonical name.
    """
    mode = {'verified_only': True} if verified_only else {}
    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end, **mode)
    if chapter_end is not None:
        facts = [fact for fact in facts if fact.chapter_id > 0]
    alias_map = await build_alias_map(novel_id, chapter_end=chapter_end, **mode)
    item_alias_map = build_item_alias_map(facts)
    try:
        org_alias_map = await build_org_alias_map(novel_id)
    except Exception:
        org_alias_map = {}

    entity_map: dict[tuple[str, str], set[int]] = defaultdict(set)

    for fact in facts:
        ch = fact.chapter_id

        for char in fact.characters:
            canonical = alias_map.get(char.name, char.name)
            entity_map[(canonical, "person")].add(ch)

        for loc in fact.locations:
            canonical = alias_map.get(loc.name, loc.name)
            entity_map[(canonical, "location")].add(ch)

        for ie in fact.item_events:
            canonical = alias_map.get(ie.item_name, ie.item_name)
            canonical = item_alias_map.get(canonical, canonical)
            entity_map[(canonical, "item")].add(ch)

        for oe in fact.org_events:
            canonical = alias_map.get(oe.org_name, oe.org_name)
            canonical = org_alias_map.get(canonical, canonical)
            entity_map[(canonical, "org")].add(ch)

        for nc in fact.new_concepts:
            entity_map[(nc.name, "concept")].add(ch)

    # ── Hallucination guard (issue #30): drop person entities that never
    # literally appear in the novel text, so encyclopedia/search never show
    # characters leaked from the LLM's pretrained knowledge.
    # 例外：第0章「设定事实」里的人物（一句话建书时从圣经种入图谱的规划人设）
    # 尚未在正文出场，不能按幻觉过滤掉。
    try:
        from src.services.hallucination_filter import get_ungrounded_persons

        person_names = [n for (n, t) in entity_map if t == "person"]
        seeded_persons = {
            char.name
            for fact in facts
            if fact.chapter_id == 0
            for char in fact.characters
        }
        candidates = [n for n in person_names if n not in seeded_persons]
        ungrounded = await get_ungrounded_persons(novel_id, candidates, alias_map)
        for name in ungrounded:
            entity_map.pop((name, "person"), None)
    except Exception as e:
        logger.warning("hallucination guard failed in get_all_entities: %s", e)

    # ── Entity type voting: resolve cross-type conflicts ──
    # When the same canonical name appears as multiple types (e.g., 林黛玉 as
    # both person and item), keep only the type with the most chapter appearances.
    _name_type_votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for (name, etype), chapters in entity_map.items():
        _name_type_votes[name][etype] = sum(chapter > 0 for chapter in chapters)

    _name_winning_type: dict[str, str] = {}
    # Type priority for tie-breaking: person > org > location > item > concept
    _TYPE_PRIORITY = {"person": 5, "org": 4, "location": 3, "item": 2, "concept": 1}
    for name, type_votes in _name_type_votes.items():
        if len(type_votes) > 1:
            # Pick type with most chapters; break ties by type priority
            winner = max(
                type_votes.items(),
                key=lambda x: (x[1], _TYPE_PRIORITY.get(x[0], 0)),
            )[0]
            _name_winning_type[name] = winner

    # ── Filter single-character entities ──
    # Non-person: always drop single-char (common nouns like 书/饭/茶)
    # Person: only keep if a longer entity shares it as surname prefix
    person_names = {name for (name, etype) in entity_map if etype == "person"}
    multi_char_persons = {name for name in person_names if len(name) >= 2}

    # Re-apply the generic-person authority at read time so collective/generic
    # references (群妖, 众小妖, 百十群妖, …) that predate the current rules — or
    # slipped past extraction — don't surface as entities. Single source of
    # truth: fact_validator._is_generic_person.
    from src.extraction.fact_validator import _is_generic_person

    entities = []
    for (name, etype), chapters in entity_map.items():
        # Skip losing types in cross-type conflicts
        if name in _name_winning_type and etype != _name_winning_type[name]:
            continue
        if etype == "person" and _is_generic_person(name, known_names=person_names):
            continue  # collective/generic reference, not a real character
        if len(name) < 2:
            if etype != "person":
                continue  # drop single-char non-person
            # Person: check if any multi-char person shares this surname prefix
            if not any(p.startswith(name) for p in multi_char_persons):
                continue  # no matching full-name entity → drop
        text_chapters = {chapter for chapter in chapters if chapter > 0}
        entities.append(
            EntitySummary(
                name=name,
                type=etype,
                chapter_count=len(text_chapters),
                first_chapter=min(text_chapters) if text_chapters else 0,
            )
        )

    # Sort by chapter count descending, then alphabetically
    entities.sort(key=lambda e: (-e.chapter_count, e.name))
    return entities
