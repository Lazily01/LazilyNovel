"""Apply sourced corrections from an independent complete-chapter reread."""
from __future__ import annotations

from src.extraction.diagnostics import record
from src.models.chapter_fact import ChapterFact, SceneContextFact, CharacterEmotionFact, CharacterAttitudeFact, CharacterLocationFact
from .source_evidence import restore_source_quotes, resolve_quote


def detail_schema(extraction_schema: dict) -> dict:
    definitions = {name: extraction_schema["$defs"][name]
                   for name in ("SceneContextFact", "CharacterEmotionFact", "CharacterAttitudeFact", "CharacterLocationFact")}
    return {"$defs": definitions, "properties": {
        "presence_updates": {"anyOf": [{"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "evidence": {"type": "string"},
            "evidence_line": {"type": ["integer", "null"]},
            "narrative_frame": {"const": "current"},
        }, "required": ["name", "evidence", "narrative_frame"]}}, {"type": "null"}]},
        "scene_contexts": {"anyOf": [{"type": "array", "items": {"$ref": "#/$defs/SceneContextFact"}}, {"type": "null"}]},
        "affect_updates": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"},
            "emotions": {"type": "array", "items": {"$ref": "#/$defs/CharacterEmotionFact"}},
            "attitudes": {"type": "array", "items": {"$ref": "#/$defs/CharacterAttitudeFact"}},
        }, "required": ["name", "emotions", "attitudes"]}},
        "location_updates": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"},
            "location_observations": {"type": "array", "items": {"$ref": "#/$defs/CharacterLocationFact"}},
        }, "required": ["name", "location_observations"]}},
        "event_corrections": {"type": "array", "items": {"type": "object", "properties": {
            "index": {"type": "integer"}, "summary": {"type": "string"},
            "actor": {"type": ["string", "null"]}, "participants": {"type": "array", "items": {"type": "string"}},
            "location": {"type": ["string", "null"]}, "evidence": {"type": "string"},
            "evidence_line": {"type": ["integer", "null"]},
            "narrative_frame": {"type": "string", "enum": ["current", "flashback", "reported", "dream", "planned", "unknown"]},
        }, "required": ["index", "summary", "actor", "participants", "location", "evidence", "narrative_frame"]}},
    }}


def apply_presence_update(fact: ChapterFact, result: dict, body: str) -> None:
    updates = result.get("presence_updates")
    if not isinstance(updates, list):
        return
    known = {character.name: character for character in fact.characters}
    names = list(fact.present_characters or [])
    for update in updates:
        if not isinstance(update, dict) or update.get("name") not in known or not resolve_quote(body, update.get("evidence"), update.get("evidence_line")):
            fact.presence_review_needed = True
            continue
        name = update["name"]
        if name in names:
            continue
        character = known[name]
        # A reread can copy a mention-only quote. New attendance needs
        # independent current-frame corroboration from the first extraction;
        # otherwise preserve the original roster and expose uncertainty.
        # Appearance alone may describe a photograph/portrait. It is not
        # independent evidence that a person participates in this scene.
        supported = any(value.narrative_frame == "current" and value.evidence.strip() in body
                 for value in character.location_observations or [] if value.evidence.strip())
        supported = supported or any(event.actor == name and event.narrative_frame == "current"
                                     and event.evidence and event.evidence.strip() in body for event in fact.events)
        if update.get("narrative_frame") != "current" or not supported:
            record("review.presence_addition_rejected", name=name, reason="no_independent_current_participation")
            fact.presence_review_needed = True
            continue
        names.append(name)
    fact.present_characters = list(dict.fromkeys(names))
    record("review.presence_applied", fact.present_characters)


def apply_review_details(fact: ChapterFact, result: dict, body: str) -> None:
    names = {character.name for character in fact.characters}
    if isinstance(result.get("scene_contexts"), list):
        source = {"scene_contexts": result["scene_contexts"]}
        restore_source_quotes(source, body)
        try:
            scenes = [SceneContextFact.model_validate(scene) for scene in source["scene_contexts"]]
        except (ValueError, TypeError):
            record("review.scenes_rejected", reason="invalid_scene_shape")
        else:
            fact.scene_contexts = scenes
    for correction in result.get("event_corrections") or []:
        if not isinstance(correction, dict):
            continue
        index = correction.get("index")
        quote = resolve_quote(body, correction.get("evidence"), correction.get("evidence_line"))
        if type(index) is not int or not 0 <= index < len(fact.events) or not quote:
            continue
        values = {key: correction.get(key) for key in ("summary", "actor", "participants", "location", "narrative_frame")}
        if not isinstance(values["summary"], str) or not values["summary"].strip():
            continue
        if not isinstance(values["participants"], list) or any(name not in names for name in values["participants"]):
            continue
        if values["actor"] is not None and values["actor"] not in names:
            continue
        from src.models.chapter_fact import EventFact
        try:
            candidate = EventFact.model_validate({**fact.events[index].model_dump(), **values, "evidence": quote})
        except (ValueError, TypeError):
            continue
        fact.events[index] = candidate
    by_name = {character.name: character for character in fact.characters}
    for update in result.get("location_updates") or []:
        if not isinstance(update, dict) or update.get("name") not in by_name or not isinstance(update.get("location_observations"), list):
            continue
        restore_source_quotes({"characters": [update]}, body)
        try:
            values = [CharacterLocationFact.model_validate(value) for value in update["location_observations"]]
        except (ValueError, TypeError):
            continue
        if any(not value.evidence.strip() or value.evidence.strip() not in body for value in values):
            continue
        by_name[update["name"]].location_observations = values
    for update in result.get("affect_updates") or []:
        if not isinstance(update, dict) or update.get("name") not in by_name:
            continue
        character = by_name[update["name"]]
        source = {"characters": [update]}
        restore_source_quotes(source, body)
        completed = set()
        for field, model in (("emotions", CharacterEmotionFact), ("attitudes", CharacterAttitudeFact)):
            if not isinstance(update.get(field), list):
                continue
            try:
                values = [model.model_validate(observation) for observation in update[field]]
            except (ValueError, TypeError):
                record("review.affect_rejected", name=character.name, field=field, reason="invalid_observation_shape")
                continue
            if any(not observation.evidence.strip() or observation.evidence.strip() not in body for observation in values):
                continue
            if field == "attitudes" and any(observation.target not in names for observation in values):
                continue
            setattr(character, field, values)
            completed.add(field)
        if completed == {"emotions", "attitudes"}:
            character.affect_review_needed = False
    from src.extraction.post_validate import apply_deterministic_fixes
    apply_deterministic_fixes(fact, body)
    record("review.details_applied", fact)
