"""Version-bound author corrections projected over automatic memory, never into it."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re


@dataclass(frozen=True)
class ChapterCorrectionSource:
    story_id: int
    chapter_id: int
    chapter_number: int
    source_digest: str
    content: str = ""
    html_content: str = ""


def describe_correction(row: dict) -> dict | None:
    payload = row.get("override_json") or {}
    if not isinstance(payload, dict) or payload.get("superseded_by"):
        return None
    raw_key = str(row.get("override_key") or "")
    kind = payload.get("kind") or ("character" if raw_key.startswith("char:") else "foreshadowing" if raw_key.startswith("fs:") else None)
    entity = payload.get("entity_key") or (raw_key[5:] if raw_key.startswith("char:") else raw_key[3:] if raw_key.startswith("fs:") else "")
    scope = payload.get("scope", "legacy")
    field = payload.get("field") or ("state" if kind == "character" else "foreshadowing")
    operation = payload.get("operation") or "replace"
    text = payload.get("corrected_text") or ""
    if kind not in ("character", "foreshadowing") or not isinstance(entity, str) or not entity.strip():
        return None
    if scope not in ("legacy", "story", "chapter") or not isinstance(text, str):
        return None
    if operation not in ("replace", "clear") or (operation == "replace" and not text.strip()):
        return None
    if scope == "story" and field not in ("profile", "foreshadowing"):
        return None
    if scope == "chapter" and (kind != "character" or field not in ("state", "emotion", "attitude")):
        return None
    if scope == "chapter" and (type(payload.get("chapter_id")) is not int or payload["chapter_id"] <= 0
            or not isinstance(payload.get("source_digest"), str)
            or re.fullmatch(r"[a-f0-9]{64}", payload["source_digest"]) is None):
        return None
    if operation == "clear" and field not in ("emotion", "attitude"):
        return None
    target = payload.get("target") or ""
    if field == "attitude" and (not isinstance(target, str) or not target.strip()):
        return None
    return {"id": row.get("id"), "kind": kind, "key": entity.strip(), "scope": scope,
            "field": field, "operation": operation, "corrected_text": text.strip(),
            "target": target.strip() if isinstance(target, str) else "",
            "chapter_id": payload.get("chapter_id"), "chapter_number": payload.get("chapter_number"),
            "source_digest": payload.get("source_digest"), "author_note": payload.get("author_note") or ""}


def correction_applies(correction: dict, source: ChapterCorrectionSource | None) -> bool:
    if correction["scope"] != "chapter":
        return True
    return bool(source and type(correction.get("chapter_id")) is int
                and correction["chapter_id"] == source.chapter_id
                and correction.get("source_digest") == source.source_digest)


def correction_key(kind: str, entity: str, scope: str, field: str,
                   chapter_id: int | None = None, target: str = "") -> str:
    if scope == "legacy":
        return ("char:" if kind == "character" else "fs:") + entity
    identity = json.dumps([kind, entity, field, target], ensure_ascii=False)
    suffix = hashlib.sha256(identity.encode()).hexdigest()
    return f"chapter:{chapter_id}:{suffix}" if scope == "chapter" else f"story:{suffix}"


def apply_world_corrections(world: dict, rows: list[dict], source: ChapterCorrectionSource | None = None) -> dict:
    for row in rows:
        correction = describe_correction(row)
        if not correction or not correction_applies(correction, source):
            continue
        kind, field, key = correction["kind"], correction["field"], correction["key"]
        if kind == "foreshadowing":
            for item in world.get("foreshadowing") or []:
                if item.get("uuid") == key:
                    item.update(summary=correction["corrected_text"], corrected=True, correction_id=correction["id"])
                    break
        elif field in ("state", "profile"):
            for item in world.get("characters") or []:
                if item.get("name") != key:
                    continue
                if field == "profile":
                    settings = item.setdefault("author_settings", [])
                    if correction["corrected_text"] not in settings:
                        settings.append(correction["corrected_text"])
                else:
                    item["summary"] = correction["corrected_text"]
                    for attribute in ("attributes", "properties"):
                        item.setdefault(attribute, {})["current_state"] = correction["corrected_text"]
                    item.update(corrected=True, correction_id=correction["id"], state_source="author")
    return world


def apply_observation_corrections(entries: dict[str, dict], rows: list[dict],
                                 source: ChapterCorrectionSource | None) -> dict[str, dict]:
    for row in rows:
        correction = describe_correction(row)
        if not correction or correction["scope"] != "chapter" or not correction_applies(correction, source):
            continue
        field = correction["field"]
        if field not in ("emotion", "attitude"):
            continue
        entry = entries.setdefault(correction["key"], {"emotions": [], "attitudes": [],
            "observations_known": False, "observations_review_needed": False})
        collection = "emotions" if field == "emotion" else "attitudes"
        if field == "emotion":
            entry[collection] = []
        else:
            entry[collection] = [o for o in entry.get(collection) or [] if o.get("target") != correction["target"]]
        if correction["operation"] == "replace":
            observation = {"label": correction["corrected_text"], "basis": "author", "evidence": "",
                           "author_note": correction["author_note"], "narrative_frame": "current"}
            if field == "attitude":
                observation["target"] = correction["target"]
            entry[collection].append(observation)
        entry["author_observation_corrected"] = True
        notes = entry.setdefault("author_observation_notes", [])
        if correction["operation"] == "clear":
            notes.append("作者清除了本章情绪标签" if field == "emotion" else f"作者清除了本章对{correction['target']}的态度标签")
    return entries
