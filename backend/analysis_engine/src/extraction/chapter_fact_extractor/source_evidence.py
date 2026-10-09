"""Resolve provider-selected source lines without repairing a fabricated quote."""
from __future__ import annotations


def source_lines(body: str) -> list[str]:
    return [line for line in body.splitlines() if line.strip()]


def quote_from_line(body: str, reference: object) -> str:
    if type(reference) is not int:
        return ""
    lines = source_lines(body)
    if not 1 <= reference <= len(lines):
        return ""
    return lines[reference - 1].strip()


def resolve_quote(body: str, quote: object, reference: object = None) -> str:
    if isinstance(quote, str) and quote.strip() and quote.strip() in body:
        return quote.strip()
    return quote_from_line(body, reference)


def source_start(body: str, quote: str, reference: object = None) -> int | None:
    """Resolve a selected line or a unique quote; never guess a repeated span."""
    if not quote:
        return None
    if type(reference) is int:
        number, offset = 0, 0
        for raw in body.splitlines(keepends=True):
            if raw.strip():
                number += 1
                if number == reference:
                    start = body.find(quote, offset)
                    if offset <= start < offset + len(raw):
                        return start
                    break
            offset += len(raw)
    first = body.find(quote)
    return first if first >= 0 and first == body.rfind(quote) else None


def restore_source_quotes(data: dict, body: str) -> None:
    fields = {
        "characters": ("appearance_evidence",), "relationships": ("evidence",),
        "scene_contexts": ("time_evidence", "location_evidence", "environment_evidence"),
        "foreshadowing": ("seed_evidence", "payoff_evidence"),
        "locations": ("parent_evidence",),
        "events": ("evidence",),
        "world_declarations": ("narrative_evidence",),
    }
    for array, quotes in fields.items():
        for item in data.get(array) or []:
            if not isinstance(item, dict):
                continue
            for field in quotes:
                if item.get(f"{field}_line") is not None:
                    item[field] = resolve_quote(body, item.get(field), item.get(f"{field}_line"))
    for character in data.get("characters") or []:
        if not isinstance(character, dict):
            continue
        for field in ("emotions", "attitudes", "location_observations"):
            for observation in character.get(field) or []:
                if not isinstance(observation, dict):
                    continue
                if observation.get("evidence_line") is not None:
                    observation["evidence"] = resolve_quote(body, observation.get("evidence"), observation.get("evidence_line"))
                if field != "location_observations":
                    quote = observation.get("evidence")
                    observation["source_start"] = source_start(body, quote.strip() if isinstance(quote, str) else "", observation.get("evidence_line"))
