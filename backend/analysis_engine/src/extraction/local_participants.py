"""Preserve sourced unnamed individuals without inventing persistent identities."""
from __future__ import annotations

import re
from src.extraction.diagnostics import record

_NON_INDIVIDUALS = frozenset({"他", "她", "它", "你", "我们", "你们", "他们", "她们", "它们", "那人", "此人", "有人", "众人", "人群", "群众", "观众", "围观人群", "诸位", "各位", "两人", "三人"})


def is_local_reference(name: str) -> bool:
    return bool(re.search(r"（第\d+章未实名）$", name))


def display_local_name(name: str) -> str:
    return re.sub(r"（第\d+章未实名）$", "", name)


def explicit_group_count(name: str) -> int | None:
    name=display_local_name(name)
    if name.startswith(("一对","一双")):
        return 2
    from shared.chinese_numbers import parse_integer
    match=re.match(r"^(\d+|[两二三四五六七八九十百千万]+)(?:个|名|位)?",name)
    return parse_integer(match.group(1)) if match else None


def covered_groups(fact, body: str) -> set[str]:
    """A roster-only view of complete, source-verified member sets."""
    import json
    import hashlib
    from src.extraction.semantic_review import claim_id,claim_identity
    present=set(fact.present_characters or [])
    result=set()
    if not body or fact.source_digest!=hashlib.sha256(body.encode()).hexdigest():return result
    for proof in fact.semantic_reviews or []:
        if proof.kind!="group_coverage" or proof.verdict!="supported" or proof.category!="complete_members" or proof.narrative_frame!="current":continue
        if proof.claim_id!=claim_id(claim_identity(proof.kind,proof.claim,proof.evidence,proof.subject,proof.target,proof.narrative_frame,proof.source_start)):continue
        try:members=json.loads(proof.claim)
        except (TypeError,ValueError):continue
        if (isinstance(members,list) and len(members)>=2 and all(isinstance(n,str)for n in members)
            and len(members)==len(set(members))==explicit_group_count(proof.subject)
            and set(members)<=present and proof.subject not in members
            and proof.evidence and proof.evidence in body and proof.support_evidence and proof.support_evidence in body):
            result.add(proof.subject)
    return result


def scope_local_references(fact) -> None:
    from src.extraction.name_references import apply_person_names
    mapping = {value.name: f"{value.name}（第{fact.chapter_id}章未实名）"
               for value in fact.local_participants if not is_local_reference(value.name)}
    apply_person_names(fact, mapping)
    for character in fact.local_participants:
        character.name = mapping.get(character.name, character.name)
        for observation in character.attitudes or []:
            observation.target = mapping.get(observation.target, observation.target)


def participation_quote(fact, character) -> str:
    if getattr(character, "presence_frame", "unknown") == "current":
        quote = getattr(character, "presence_evidence", "").strip()
        if quote:
            return quote
    for observation in character.location_observations or []:
        if observation.narrative_frame == "current" and observation.evidence.strip():
            return observation.evidence.strip()
    for event in fact.events:
        if event.actor == character.name and event.narrative_frame == "current" and event.evidence:
            return event.evidence.strip()
    return ""


def preserve_local_participants(fact, rejected, *, resolved_names=()) -> list:
    """Input evidence was validated against the source before name filtering.

    Readers check the source hash and quote again. Pronouns, crowds and mere
    mentions cannot become additional people. This list never feeds NameResolver.
    """
    from src.extraction.fact_validator._functions import _is_generic_person
    local = list(fact.local_participants)
    resolved = set(resolved_names)
    for character in rejected:
        name = character.name.strip()
        reason = _is_generic_person(name) or ""
        if (name not in (fact.present_characters or []) or name in resolved
            or name in _NON_INDIVIDUALS or len(name) < 2 or name.endswith("们")
            or "group" in reason or re.match(r"^(?:众|群|一群|数名|几名|许多|无数)", name)):
            continue
        quote = participation_quote(fact, character)
        if not quote:
            continue
        if not any(value.name == name for value in local):
            local.append(character.model_copy(deep=True))
            record("validator.local_participant_preserved", name=name, evidence=quote,
                   reason="source_backed_individual_without_stable_identity")
    return [value for value in local if value.name not in resolved]
