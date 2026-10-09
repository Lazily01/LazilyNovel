"""Keep unresolved questions atomic and ledger identities server-checked."""
from __future__ import annotations

from src.extraction.diagnostics import record
from src.models.chapter_fact import ForeshadowingFact
from .source_evidence import resolve_quote


def prior_candidate(candidates: dict, identity, chapter: int):
    candidate = candidates.get(identity)
    if (not candidate or candidate.get("truncated")
        or type(candidate.get("source_chapter")) is not int
        or not 0 < candidate["source_chapter"] < chapter
        or not candidate.get("source_digest")):
        return None
    return candidate


def normalize_ids(fact, candidates: dict) -> None:
    for seed in fact.foreshadowing:
        seed.source_chapter = fact.chapter_id
        if seed.canonical_id and not prior_candidate(candidates, seed.canonical_id, fact.chapter_id):
            record("post.seed_identity_removed", name=seed.name, identity=seed.canonical_id,
                   reason="identity_not_a_verified_preceding_candidate")
            seed.canonical_id = None
        if seed.canonical_id:
            seed.source_chapter = candidates[seed.canonical_id]["source_chapter"]
        if seed.status != "paid_off":
            seed.payoff_of = None
        elif not prior_candidate(candidates, seed.payoff_of, fact.chapter_id):
            seed.payoff_of = None
        elif seed.payoff_of:
            seed.source_chapter = candidates[seed.payoff_of]["source_chapter"]


def apply_pending_updates(fact, original_pending: list, updates, candidates: dict, body: str) -> None:
    """An independent reread may bind a known ID or refine a new question.

    A prior ID never changes its question. A new compound seed can become its
    still-unanswered atomic part; empty/invalid answers do not silently delete.
    """
    if not isinstance(updates, list):
        return
    replacements = {}
    for update in updates:
        if not isinstance(update, dict):
            continue
        index = update.get("index")
        if type(index) is not int or not 0 <= index < len(original_pending):
            continue
        original = original_pending[index]
        if original.status != "pending" or not any(original is value for value in fact.foreshadowing):
            continue
        values = update.get("unanswered_questions")
        if not isinstance(values, list) or not values:
            continue
        refined = []
        for value in values:
            if not isinstance(value, dict):
                continue
            question, name = value.get("question"), value.get("name")
            quote = resolve_quote(body, value.get("evidence"), value.get("evidence_line"))
            if not quote or not isinstance(question, str) or not question.strip() or not isinstance(name, str) or not name.strip():
                continue
            identity = value.get("canonical_id") or original.canonical_id
            target = prior_candidate(candidates, identity, fact.chapter_id)
            if identity and target is None:
                continue
            refined.append(ForeshadowingFact(
                name=target.get("name") or name.strip() if target else name.strip(),
                content=target.get("content") or original.content if target else question.strip(),
                canonical_id=identity if target else None,
                source_chapter=target["source_chapter"] if target else fact.chapter_id,
                seed_evidence=quote, related=list(original.related), status="pending",
            ))
        if refined:
            replacements[id(original)] = refined
            record("review.pending_refined", name=original.name, before=original.content,
                   questions=[seed.model_dump() for seed in refined])
    fact.foreshadowing = [replacement for seed in fact.foreshadowing
                         for replacement in replacements.get(id(seed), [seed])]


def pending_schema() -> dict:
    return {"type": "array", "items": {"type": "object", "properties": {
        "index": {"type": "integer"},
        "unanswered_questions": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "question": {"type": "string"},
            "canonical_id": {"type": ["string", "null"]},
            "evidence": {"type": "string"}, "evidence_line": {"type": ["integer", "null"]},
        }, "required": ["name", "question", "canonical_id", "evidence"]}},
    }, "required": ["index", "unanswered_questions"]}}
