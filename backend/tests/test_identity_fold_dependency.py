"""A source-only equality proposal cannot destroy unverified participants."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from src.extraction import chapter_grounding, participant_review, event_review, scene_context_review
from src.extraction.semantic_review import (
    MEMORY_CONTRACT_VERSION, collect_claims, project_semantic_fact, review_complete,
    review_identity_links, review_source_support,
)
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ChapterFact


BODY = "门边的守卫推开窗户。\n楼梯口的男人放下行李。\n门边的守卫和楼梯口的男人不是同一个人，两人隔着走廊互相望着。"
REFERENCES = ["门边的守卫", "楼梯口的男人"]
CANONICAL = "门边的守卫（第1章未实名）"


def links(body=BODY):
    return [{"id": 0, "canonical_name": CANONICAL,
             "canonical_reference": REFERENCES[0], "alias_reference": REFERENCES[1],
             "evidence": [body.splitlines()[-1]], "evidence_source_ids": ["S0003"],
             "canonical_anchor": body.splitlines()[0], "alias_anchor": body.splitlines()[1]}]


class IdentityReviewer:
    def __init__(self, verdict):
        self.verdict, self.calls = verdict, []

    async def generate(self, **kwargs):
        payload = json.loads(kwargs["prompt"])
        if "event_parties" in kwargs["format"]["properties"]:
            return {"event_parties": [{"id": q["id"], "roles": [{"person": n, "role": "executor",
                "source_line": 1, "reason": "夹具的源两项真实动作"} for n in q["people"]]} for q in payload["queries"]]}, LlmUsage()
        self.calls.append(payload)
        return {"decisions": [{"id": item["id"], "verdict": self.verdict,
            "reason": "独立源核对两端引用", "support_line": 3 if self.verdict == "supported" else None,
            "category": "established_reference", "same_entity": self.verdict == "supported", "counter_line": None, "replacement_claim": None,
            "replacement_line": None, "replacement_category": None} for item in payload["claims"]]}, LlmUsage(3, 2, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict, approved", [("supported", [0]), ("rejected", []), ("uncertain", [])])
async def test_only_independently_supported_literal_link_may_fold(verdict, approved):
    body = BODY.replace("不是同一个人", "是同一个人") if verdict == "supported" else BODY
    reviewer = IdentityReviewer(verdict)
    result = await review_identity_links(body, reviewer, links(body), novel_id="qa", chapter_id=1)
    assert result.complete and result.supported_link_ids == approved
    assert result.usage.total_tokens == 5
    assert all(item.verdict == "supported" for item in result.identity_reviews)
    assert reviewer.calls[0]["identity_link_contexts"][0]["alias_anchor"] == body.splitlines()[1]


@pytest.mark.asyncio
async def test_malformed_identity_protocol_cannot_complete_or_fold_and_retains_usage():
    class BadReviewer:
        calls = 0

        async def generate(self, **kwargs):
            self.calls += 1
            claim = json.loads(kwargs["prompt"])["claims"][0]
            # Even all expected IDs plus an unsolicited one is a bad protocol.
            return {"decisions": [{"id": claim["id"], "verdict": "supported",
                "reason": "不可靠", "support_line": 3}, {"id": "invented"}]}, LlmUsage(2, 1, 3)

    reviewer = BadReviewer()
    result = await review_identity_links(BODY, reviewer, links(), novel_id="qa", chapter_id=1)
    assert reviewer.calls == 2
    assert result.usage.total_tokens == 6
    assert not result.complete and result.supported_link_ids == [] and result.identity_reviews == []


@pytest.mark.asyncio
async def test_identity_transport_failure_has_no_trusted_fallback():
    class Broken:
        async def generate(self, **_kwargs):
            error = RuntimeError("interrupted")
            error.usage = LlmUsage(4, 1, 5)
            raise error

    result = await review_identity_links(BODY, Broken(), links(), novel_id="qa", chapter_id=1)
    assert not result.complete and not result.supported_link_ids and not result.identity_reviews
    assert result.usage.total_tokens == 5


async def approved_fact():
    body = BODY.replace("不是同一个人", "是同一个人")
    result = await review_identity_links(body, IdentityReviewer("supported"), links(body), novel_id="qa", chapter_id=1)
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_digest=hashlib.sha256(body.encode()).hexdigest(), source_review_complete=True,
        characters=[{"name": CANONICAL, "new_aliases": [REFERENCES[1]]}], present_characters=[],
        events=[{"summary": REFERENCES[1] + "放下行李", "actor": CANONICAL,
                 "participants": [CANONICAL], "type": "其他", "evidence": body.splitlines()[1],
                 "narrative_frame": "current"}], semantic_reviews=result.identity_reviews)
    return body, fact


@pytest.mark.asyncio
async def test_final_pass_reuses_same_source_approved_link_instead_of_reversing_fold():
    body, fact = await approved_fact()

    class OtherClaims:
        async def generate(self, **kwargs):
            if "event_parties" in kwargs["format"]["properties"]:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n, "role": "executor", "source_line": 2,
                    "reason": "有效源行动者，同体证明不重判"} for n in q["people"]]}
                    for q in json.loads(kwargs["prompt"])["queries"]]}, LlmUsage()
            claims = json.loads(kwargs["prompt"])["claims"]
            assert claims and not any(item["kind"] == "identity" for item in claims)
            return {"decisions": [{"id": item["id"], "verdict": "supported",
                "reason": "同人链接已独立核过，行动有源", "support_line": 2,
                "category": "single_actor"} for item in claims]}, LlmUsage(1, 1, 2)

    await review_source_support(fact, body, OtherClaims())
    assert review_complete(fact)
    projected = project_semantic_fact(fact)
    assert projected.characters[0].new_aliases == [REFERENCES[1]]
    assert projected.events[0].actor == CANONICAL


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["source", "canonical", "alias", "proof"])
async def test_fold_dependency_mismatch_fails_closed_before_provider(change):
    body, fact = await approved_fact()
    if change == "source":
        body += "后来又来了另一个人。"
    elif change == "canonical":
        fact.characters[0].name = "另一个守卫（第1章未实名）"
    elif change == "alias":
        fact.characters[0].new_aliases = []
    else:
        fact.semantic_reviews[0].subject = "另一个人"

    class Forbidden:
        async def generate(self, **_kwargs):
            raise AssertionError("不能在已fold身份依赖失效后当成普通alias重新裁掉")

    await review_source_support(fact, body, Forbidden())
    assert not fact.source_review_complete and not review_complete(fact)
    assert fact.events[0].actor == CANONICAL  # Paid intermediate stays recoverable.


@pytest.mark.asyncio
async def test_old_capability_identity_does_not_skip_new_independent_review():
    body, fact = await approved_fact()
    fact.memory_contract_version = MEMORY_CONTRACT_VERSION - 1
    reviewer = IdentityReviewer("rejected")
    await review_source_support(fact, body, reviewer)
    assert any(item["kind"] == "identity" for call in reviewer.calls for item in call["claims"])
    assert all(item.verdict == "rejected" for item in fact.semantic_reviews)


@pytest.mark.asyncio
async def test_grounding_retains_fold_dependency_across_failed_final_review_and_retry(monkeypatch):
    body, fact = await approved_fact()
    fact.source_review_signature = chapter_grounding._source_stage_signature(fact)

    async def forbidden(*_args):
        raise AssertionError("同源已完成域重试不应重做破坏性归并")

    monkeypatch.setattr(participant_review, "review_participants", forbidden)

    class Broken:
        async def generate(self, **_kwargs):
            raise RuntimeError("transport")

    await chapter_grounding.review_chapter_grounding(fact, body, Broken())
    assert fact.source_review_complete and not review_complete(fact)
    assert len(fact.semantic_reviews) == 1 and fact.semantic_reviews[0].kind == "identity"
    reviewer = IdentityReviewer("supported")
    await chapter_grounding.review_chapter_grounding(fact, body, reviewer)
    assert review_complete(fact)
    assert not any(item["kind"] == "identity" for item in reviewer.calls[0]["claims"])


@pytest.mark.asyncio
async def test_participant_supported_link_is_handed_to_final_gate(monkeypatch):
    body, fact = await approved_fact()
    approved = fact.semantic_reviews
    fact.source_review_complete = False
    fact.semantic_reviews = None

    async def participants(*_args):
        return SimpleNamespace(usage=LlmUsage(2, 1, 3), complete=True, identity_reviews=approved)

    async def events(*_args):
        return SimpleNamespace(usage=LlmUsage(), complete=True)

    async def scenes(*_args):
        return SimpleNamespace(usage=LlmUsage(), complete=True, candidate_scenes=[])

    monkeypatch.setattr(participant_review, "review_participants", participants)
    monkeypatch.setattr(event_review, "review_event_facts", events)
    monkeypatch.setattr(scene_context_review, "review_scene_contexts", scenes)
    reviewer = IdentityReviewer("supported")
    usage = await chapter_grounding.review_chapter_grounding(fact, body, reviewer)
    assert usage.total_tokens == 8 and review_complete(fact)
    assert not any(item["kind"] == "identity" for item in reviewer.calls[0]["claims"])


class SourceProposalThenIndependentReview:
    """Intentionally wrong source-only proposal; the verifier remains separate."""
    def __init__(self, verdict):
        self.verdict = verdict

    async def generate(self, **kwargs):
        payload = json.loads(kwargs["prompt"])
        if "presence_contexts" in kwargs["format"]["properties"]:
            return {"presence_contexts": [{"id": q["id"], "context": "current_entity", "source_line": 1,
                "reason": "本章源实际两人动作，身份另核"} for q in payload["queries"]]}, LlmUsage()
        if "event_parties" in kwargs["format"]["properties"]:
            return {"event_parties": [{"id": q["id"], "roles": [{"person": n, "role": "executor", "source_line": 1,
                "reason": "各事件一个明确动作主体"} for n in q["people"]]} for q in payload["queries"]]}, LlmUsage()
        if "claims" in payload:
            decisions = []
            for item in payload["claims"]:
                verdict = self.verdict if item["kind"] == "identity" else "supported"
                if item["kind"] == "identity":
                    number = 3 if verdict == "supported" else None
                else:
                    number = next((line["line"] for line in payload["source_lines"]
                                   if item["evidence"] and item["evidence"] in line["text"]), 1)
                decisions.append({"id": item["id"], "verdict": verdict,
                    "reason": "独立检查实际源引用", "same_entity": verdict == "supported", "support_line": number, "category": "established_reference" if item["kind"] == "identity" else "single_actor"})
            return {"decisions": decisions}, LlmUsage(2, 1, 3)
        ids = [row["source_id"] for row in payload["source_lines"]]
        if "participants" in kwargs["format"]["properties"]:
            return {"participants": [{"reference": name, "source_id": ids[index]}
                for index, name in enumerate(REFERENCES)]}, LlmUsage(2, 1, 3)
        return {"decisions": [{"id": index, "narrative_frame": "current", "participation": "acting",
            "identity_kind": "unnamed", "support_source_id": ids[index], "current_source_id": ids[index],
            "identity_source_id": None, "existing_candidate": None, "same_identity": False,
            "reason": "两个实际源动作"} for index in range(2)],
            "coreferences": [{"reference_id": 1, "target_id": 0, "basis": "explicit_identity",
                "evidence_source_ids": [ids[2]], "scene_start_source_id": None,
                "scene_end_source_id": None, "scene_count_source_id": None}]}, LlmUsage(2, 1, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", ["rejected", "uncertain", "supported"])
async def test_actual_participant_fold_waits_for_identity_and_keeps_each_real_action(verdict):
    body = ("门边的守卫推开窗户。\n楼梯口的男人放下行李。\n楼梯口的男人就是门边的守卫，他走到了楼梯旁。"
            if verdict == "supported" else BODY)
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        events=[{"summary": name + action, "actor": name, "participants": [name],
                 "type": "其他", "evidence": quote, "narrative_frame": "current"}
                for name, action, quote in zip(REFERENCES, ["推开窗户", "放下行李"], body.splitlines())])
    reviewer = SourceProposalThenIndependentReview(verdict)
    result = await participant_review.review_participants(fact, body, reviewer)
    assert result.complete
    fact.semantic_reviews = result.identity_reviews or None
    fact.source_review_complete = True
    await review_source_support(fact, body, reviewer)
    assert review_complete(fact)
    projected = project_semantic_fact(fact)
    assert len(projected.events) == 2
    if verdict == "supported":
        assert len(projected.local_participants) == 1
        assert len({item.actor for item in projected.events}) == 1
        assert projected.local_participants[0].new_aliases == [REFERENCES[1]]
    else:
        assert len(projected.local_participants) == 2
        assert len({item.actor for item in projected.events}) == 2
        assert all(not person.new_aliases for person in projected.local_participants)
        # The consumed per-person actor history stays isolated rather than
        # losing the second action or making both actions the first person's.
        history = {person.name: [item.summary for item in projected.events if item.actor == person.name]
                   for person in projected.local_participants}
        assert sorted(map(len, history.values())) == [1, 1]


@pytest.mark.asyncio
async def test_participant_identity_disconnect_keeps_original_paid_actors_and_roster():
    class BrokenIdentity(SourceProposalThenIndependentReview):
        async def generate(self, **kwargs):
            if "claims" in json.loads(kwargs["prompt"]):
                error = RuntimeError("identity connection lost")
                error.usage = LlmUsage(4, 1, 5)
                raise error
            return await super().generate(**kwargs)

    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_digest=hashlib.sha256(BODY.encode()).hexdigest(),
        characters=[{"name": name} for name in REFERENCES], present_characters=list(REFERENCES),
        events=[{"summary": name + action, "actor": name, "participants": [name], "type": "其他",
                 "evidence": quote, "narrative_frame": "current"}
                for name, action, quote in zip(REFERENCES, ["推开窗户", "放下行李"], BODY.splitlines())])
    before = fact.model_dump()
    result = await participant_review.review_participants(fact, BODY, BrokenIdentity("rejected"))
    assert not result.complete and result.usage.total_tokens == 11
    assert fact.model_dump() == before and not review_complete(fact)
