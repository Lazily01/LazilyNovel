"""Complete-source domain reviews followed by independent support verification."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging

from src.extraction.diagnostics import record
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, review_source_support
from src.infra.llm_client import LlmUsage

logger = logging.getLogger(__name__)
_REVIEW_STEP_TIMEOUT_S = 240


async def _review_step(name: str, coro):
    """Single review step with a hard timeout and visible progress.

    The bundle is six sequential LLM reviews; without per-step logging a hung
    provider looks exactly like a permanently stuck analysis task.
    """
    logger.info("grounding review %s 开始", name)
    try:
        result = await asyncio.wait_for(coro, timeout=_REVIEW_STEP_TIMEOUT_S)
    except asyncio.TimeoutError:
        logger.warning("grounding review %s 超时（%ss）", name, _REVIEW_STEP_TIMEOUT_S)
        raise
    logger.info("grounding review %s 完成", name)
    return result


def _signature(fact) -> str:
    return hashlib.sha256(json.dumps(fact.model_dump(mode="json"), sort_keys=True,
                                    ensure_ascii=False).encode()).hexdigest()


def _source_stage_signature(fact) -> str:
    data = fact.model_dump(mode="json", exclude={"semantic_reviews", "source_review_complete", "source_review_signature"})
    # Group membership is a source-domain proposal. Verdicts change during the
    # final review, but changing the proposed members must invalidate reuse.
    data['group_coverage_proposals'] = [
        {key: getattr(review, key) for key in (
            'claim_id', 'kind', 'claim', 'evidence', 'subject', 'target',
            'narrative_frame', 'source_start',
        )}
        for review in fact.semantic_reviews or [] if review.kind == 'group_coverage'
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _add_usage(total, part) -> None:
    if part is not None:
        total.prompt_tokens += part.prompt_tokens
        total.completion_tokens += part.completion_tokens
        total.total_tokens += part.total_tokens


async def review_chapter_grounding(fact, body: str, llm):
    """Keep paid candidates on any incomplete review; never self-certify output.

    A private working copy avoids overwriting concurrent changes to the caller's
    candidate. Original proposals and intermediate responses remain in trace.
    ``source_review_complete`` records protocol completion, not semantic truth.
    """
    from src.extraction.participant_review import review_participants
    from src.extraction.event_review import review_event_facts
    from src.extraction.scene_context_review import review_scene_contexts
    from src.extraction.item_review import review_item_facts
    from src.extraction.state_review import review_character_states
    from src.extraction.relationship_review import review_relationship_facts

    total = LlmUsage()
    source = hashlib.sha256(body.encode()).hexdigest()
    grounded = (fact.memory_contract_version >= MEMORY_CONTRACT_VERSION and fact.source_review_complete
                and fact.source_digest == source and fact.source_review_signature == _source_stage_signature(fact))
    identity_reviews = ([item.model_copy(deep=True) for item in fact.semantic_reviews or []
                         if item.kind == "group_coverage" or item.kind == "identity" and item.verdict == "supported"]
                        if fact.memory_contract_version >= MEMORY_CONTRACT_VERSION else [])
    record("source_grounding.input", fact)
    fact.memory_contract_version = MEMORY_CONTRACT_VERSION
    fact.source_review_complete = False
    fact.semantic_reviews = None
    captured = _signature(fact)
    working = fact.model_copy(deep=True)
    working.semantic_reviews = identity_reviews or None
    if not body.strip() or working.source_digest and working.source_digest != source:
        record("source_grounding.failed", reason="empty_or_changed_source")
        return total
    working.source_digest = source
    try:
        if grounded:
            working.source_review_complete = True
            record("source_grounding.reused", provider_domain_calls=0)
            _add_usage(total, await _review_step("source_support", review_source_support(working, body, llm)))
            return total
        participant = await _review_step("participant", review_participants(working, body, llm))
        _add_usage(total, participant.usage)
        if not participant.complete:
            record("source_grounding.failed", reason="participant_protocol_incomplete")
            return total
        # Only independently supported source links were allowed to fold. Keep
        # those exact claim dependencies through later domains and paid retries.
        reviewed = {item.claim_id: item for item in working.semantic_reviews or []}
        for item in getattr(participant, "identity_reviews", []) or []:
            reviewed[item.claim_id] = item.model_copy(deep=True)
        working.semantic_reviews = list(reviewed.values()) or None
        events = await _review_step("event", review_event_facts(working, body, llm))
        _add_usage(total, events.usage)
        if not events.complete:
            record("source_grounding.failed", reason="event_protocol_incomplete")
            return total
        scenes = await _review_step("scene", review_scene_contexts(working, body, llm))
        _add_usage(total, scenes.usage)
        if not scenes.complete or scenes.candidate_scenes is None:
            record("source_grounding.failed", reason="scene_protocol_incomplete")
            return total
        working.scene_contexts = scenes.candidate_scenes
        relationships = await _review_step("relationship", review_relationship_facts(working, body, llm))
        _add_usage(total, relationships.usage)
        if not relationships.complete:
            record('source_grounding.failed', reason='relationship_protocol_incomplete')
            return total
        items=await _review_step("item", review_item_facts(working,body,llm))
        _add_usage(total,items.usage)
        if not items.complete:
            record("source_grounding.failed",reason="item_protocol_incomplete")
            return total
        states=await _review_step("state", review_character_states(working,body,llm))
        _add_usage(total,states.usage)
        if not states.complete:
            record("source_grounding.failed",reason="state_recall_protocol_incomplete")
            return total
        working.source_review_complete = True
        working.source_review_signature = _source_stage_signature(working)
        _add_usage(total, await _review_step("source_support", review_source_support(working, body, llm)))
        record("source_grounding.complete", fact=working.model_dump())
    except Exception as error:
        _add_usage(total, getattr(error, "usage", None))
        working.source_review_complete = False
        working.semantic_reviews = [item for item in working.semantic_reviews or []
                                    if item.kind == "identity" and item.verdict == "supported"] or None
        record("source_grounding.failed", reason=type(error).__name__)
    finally:
        if _signature(fact) == captured:
            for name in type(fact).model_fields:
                setattr(fact, name, getattr(working, name))
        else:
            record("source_grounding.discarded", reason="candidate_changed_during_review")
    return total
