"""The complete source pipeline never promotes partial protocol results."""
from types import SimpleNamespace

import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION

from src.extraction import chapter_grounding, participant_review, event_review, scene_context_review
from src.extraction.semantic_review import collect_claims, review_complete, project_semantic_fact
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ChapterFact, CharacterFact, FactSemanticReview


def test_group_membership_is_signed_but_support_verdict_is_not():
    fact = ChapterFact(novel_id='qa', chapter_id=1, semantic_reviews=[
        FactSemanticReview(claim_id='group-1', kind='group_coverage',
            subject='两个旅人', claim='["宁安", "林悦"]', evidence='两人正是宁安和林悦。')
    ])
    signature = chapter_grounding._source_stage_signature(fact)
    fact.semantic_reviews[0].verdict = 'supported'
    fact.semantic_reviews[0].reason = '完整成员集合得到源文支持'
    assert chapter_grounding._source_stage_signature(fact) == signature
    fact.semantic_reviews[0].claim = '["宁安", "赵河"]'
    assert chapter_grounding._source_stage_signature(fact) != signature


@pytest.mark.asyncio
async def test_domain_order_and_all_paid_usage_are_preserved(monkeypatch):
    calls = []

    async def participants(fact, *_args):
        calls.append("presence")
        fact.present_characters = []
        return SimpleNamespace(usage=LlmUsage(2, 1, 3), complete=True)

    async def events(*_args):
        calls.append("events")
        return SimpleNamespace(usage=LlmUsage(3, 1, 4), complete=True)

    async def scenes(*_args):
        calls.append("scenes")
        return SimpleNamespace(usage=LlmUsage(4, 1, 5), complete=True, candidate_scenes=[])

    async def semantic(fact, *_args):
        calls.append("semantic")
        assert fact.source_review_complete
        fact.semantic_reviews = []
        return LlmUsage(5, 1, 6)

    monkeypatch.setattr(participant_review, "review_participants", participants)
    monkeypatch.setattr(event_review, "review_event_facts", events)
    monkeypatch.setattr(scene_context_review, "review_scene_contexts", scenes)
    monkeypatch.setattr(chapter_grounding, "review_source_support", semantic)
    fact = ChapterFact(novel_id="qa", chapter_id=1)
    usage = await chapter_grounding.review_chapter_grounding(fact, "空院子里下着雨。", object())
    assert calls == ["presence", "events", "scenes", "semantic"]
    assert usage.total_tokens == 18
    assert review_complete(fact)


@pytest.mark.asyncio
async def test_incomplete_domain_keeps_paid_candidate_and_cannot_become_current(monkeypatch):
    original = ChapterFact(novel_id="qa", chapter_id=1, events=[{
        "summary": "宁安在门口等候", "type": "其他", "actor": "宁安"}])

    async def incomplete(*_args):
        return SimpleNamespace(usage=LlmUsage(10, 2, 12), complete=False)

    async def forbidden(*_args):
        raise AssertionError("前阶段未完成不能进入后续可信门闸")

    monkeypatch.setattr(participant_review, "review_participants", incomplete)
    monkeypatch.setattr(event_review, "review_event_facts", forbidden)
    usage = await chapter_grounding.review_chapter_grounding(original, "宁安在门口等候。", object())
    assert usage.total_tokens == 12
    assert original.events[0].summary == "宁安在门口等候"
    assert original.memory_contract_version == MEMORY_CONTRACT_VERSION and not original.source_review_complete
    assert original.semantic_reviews is None and not review_complete(original)


@pytest.mark.asyncio
async def test_retry_reuses_completed_source_domains_only_when_candidate_fingerprint_matches(monkeypatch):
    import hashlib
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True,
        source_digest=hashlib.sha256("空房间没有人。".encode()).hexdigest(), present_characters=[], scene_contexts=[])
    fact.source_review_signature = chapter_grounding._source_stage_signature(fact)

    async def forbidden(*_args):
        raise AssertionError("完整同源阶段不应重复付费")

    async def support(candidate, *_args):
        candidate.semantic_reviews = []
        return LlmUsage(2, 1, 3)

    monkeypatch.setattr(participant_review, "review_participants", forbidden)
    monkeypatch.setattr(chapter_grounding, "review_source_support", support)
    assert (await chapter_grounding.review_chapter_grounding(fact, "空房间没有人。", object())).total_tokens == 3
    assert review_complete(fact)
    fact.characters.append(CharacterFact(name="新修改的人"))
    await chapter_grounding.review_chapter_grounding(fact, "空房间没有人。", object())
    assert not fact.source_review_complete


@pytest.mark.asyncio
async def test_old_capability_candidate_reuses_paid_primary_but_reruns_changed_domains(monkeypatch):
    import hashlib
    body = "空房间没有人。"
    fact = ChapterFact(novel_id="qa", chapter_id=1,
        memory_contract_version=MEMORY_CONTRACT_VERSION - 1,
        source_review_complete=True, source_digest=hashlib.sha256(body.encode()).hexdigest(),
        present_characters=[], scene_contexts=[])
    fact.source_review_signature = chapter_grounding._source_stage_signature(fact)
    calls = []

    async def participants(*_args):
        calls.append("changed_domains")
        return SimpleNamespace(usage=LlmUsage(1, 1, 2), complete=False)

    async def forbidden(*_args):
        raise AssertionError("旧能力版本不能跳过新身份/场景规则")

    monkeypatch.setattr(participant_review, "review_participants", participants)
    monkeypatch.setattr(chapter_grounding, "review_source_support", forbidden)
    assert not review_complete(fact)
    usage = await chapter_grounding.review_chapter_grounding(fact, body, object())
    assert calls == ["changed_domains"] and usage.total_tokens == 2
    assert fact.memory_contract_version == MEMORY_CONTRACT_VERSION
    assert not fact.source_review_complete


def test_whole_scene_claim_and_event_metadata_changes_invalidate_old_verification():
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True,
        events=[{"summary": "宁安交还旧信", "type": "其他", "actor": "宁安", "participants": ["宁安", "林悦"],
                 "location": "门口", "evidence": "宁安在门口把旧信交还林悦。", "narrative_frame": "current"}],
        scene_contexts=[{"location": "门口", "location_evidence": "宁安在门口把旧信交还林悦。",
                         "environment": "关了灯", "environment_evidence": "后来关了灯。", "narrative_frame": "current"}])
    claims = collect_claims(fact)
    assert any(claim["kind"] == "scene" for claim in claims)
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"], **{key: value for key, value in claim.items() if key != "id"},
        verdict="rejected" if claim["kind"] == "scene" else "supported") for claim in claims]
    assert review_complete(fact)
    assert project_semantic_fact(fact).scene_contexts == []
    from app.services.memory_upgrade import classify_memory
    fact.source_digest = "a" * 64
    assert classify_memory(project_semantic_fact(fact).model_dump(), fact.source_digest, projected=True) == "current"
    fact.events[0].participants = ["宁安", "另一个人"]
    assert not review_complete(fact)
    assert classify_memory(fact.model_dump(), fact.source_digest) == "review_pending"


def test_rejected_local_presence_and_unsupported_aliases_cannot_reappear():
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True,
        present_characters=["宁安"], characters=[{"name": "宁安", "new_aliases": ["镜像"]}],
        local_participants=[{"name": "镜像（第1章未实名）", "presence_evidence": "照片中有个镜像。", "presence_frame": "reported"}])
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"], **{key: value for key, value in claim.items() if key != "id"},
        verdict="supported" if claim["kind"] == "presence" and claim["subject"] == "宁安" else "rejected") for claim in collect_claims(fact)]
    view = project_semantic_fact(fact)
    assert view.local_participants == [] and view.characters[0].new_aliases == []
    assert fact.characters[0].new_aliases == ["镜像"]  # Paid raw output remains inspectable.


def test_all_consumed_domains_need_support_not_just_event_summary():
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True,
        characters=[{"name": "宁安", "abilities_gained": [{"name": "梦里飞行", "dimension": "能力", "description": "已经获得"}]}],
        item_events=[{"item_name": "旧信", "item_type": "文书", "action": "获得", "actor": "宁安"}],
        org_events=[{"org_name": "档案馆", "action": "加入", "member": "宁安"}],
        new_concepts=[{"name": "读心术", "category": "能力", "definition": "无需接触就能读所有人思想"}],
        locations=[{"name": "档案馆", "type": "地点", "description": "有地下三层"}],
        spatial_relationships=[{"source": "档案馆", "target": "医院", "relation_type": "adjacent", "narrative_evidence": "他想去医院。"}],
        world_declarations=[{"declaration_type": "portal", "content": {"from": "门口", "to": "医院"}, "narrative_evidence": "他想去医院。"}])
    claims = collect_claims(fact)
    assert {claim["kind"] for claim in claims} == {"ability", "item", "organization", "concept", "place_profile", "spatial", "world_declaration"}
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"], **{key: value for key, value in claim.items() if key != "id"},
        verdict="rejected") for claim in claims]
    projected = project_semantic_fact(fact)
    assert projected.characters[0].abilities_gained == []
    for field in ("item_events", "org_events", "new_concepts", "locations", "spatial_relationships", "world_declarations"):
        assert getattr(projected, field) == []
        assert getattr(fact, field)  # Raw paid candidate stays inspectable.
