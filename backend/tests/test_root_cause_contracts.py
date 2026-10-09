"""Generic regressions for the actual multi-stage failures found in the audit."""
from types import SimpleNamespace

import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION

from src.models.chapter_fact import ChapterFact, CharacterFact, EventFact, LocationFact, RelationshipFact, ForeshadowingFact
from src.extraction.fact_validator import FactValidator
from src.extraction.chapter_fact_extractor.pending_review import normalize_ids, apply_pending_updates


def test_presence_reread_recovers_an_observed_named_person_without_inventing_identity():
    from src.extraction.chapter_fact_extractor.review_details import apply_presence_update
    body = "周航站在门口，沈宁向他挥手。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[CharacterFact(name="周航", location_observations=[{"location": "门口", "evidence": body, "narrative_frame": "current"}]), CharacterFact(name="沈宁")], present_characters=["沈宁"])
    apply_presence_update(fact, {"presence_updates": [{"name": "周航", "evidence": body, "narrative_frame": "current"}]}, body)
    assert set(fact.present_characters) == {"周航", "沈宁"}
    apply_presence_update(fact, {"presence_updates": [{"name": "不存在的人", "evidence": body}]}, body)
    assert set(fact.present_characters) == {"周航", "沈宁"} and fact.presence_review_needed


def test_presence_reread_cannot_turn_mentioned_parent_or_boss_into_current_actor():
    from src.extraction.chapter_fact_extractor.review_details import apply_presence_update
    body = "周航说：老板叫我来，他父亲已经去世三年。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, present_characters=["周航"],
        characters=[CharacterFact(name="周航"), CharacterFact(name="老板"), CharacterFact(name="父亲")])
    apply_presence_update(fact, {"presence_updates": [
        {"name": "老板", "evidence": body, "narrative_frame": "current"},
        {"name": "父亲", "evidence": body, "narrative_frame": "current"}]}, body)
    assert fact.present_characters == ["周航"]
    assert fact.presence_review_needed


def test_body_sensation_and_portrait_are_not_emotion_or_current_actor_state():
    from src.extraction.post_validate import apply_deterministic_fixes
    from app.services.memory_facts import _is_current_character_state
    body = "周航后槽牙发酸，照片里的沈宁戴着眼镜。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, present_characters=["周航"], characters=[
        CharacterFact(name="周航", emotions=[{"label": "发酸", "evidence": body, "narrative_frame": "current"}]),
        CharacterFact(name="沈宁", appearance="戴着眼镜", appearance_frame="current", appearance_evidence=body)])
    cleaned = apply_deterministic_fixes(fact, body)
    assert cleaned.characters[0].emotions == []
    assert cleaned.characters[0].affect_review_needed
    assert not _is_current_character_state(cleaned, cleaned.characters[1])


def test_environment_cannot_add_another_sentences_details_and_actions_are_not_affect():
    from src.extraction.post_validate import apply_deterministic_fixes
    body = "雨落在屋顶上。窗边有把椅子。周航盯着沈宁，提醒他关门。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[
        CharacterFact(name="周航", emotions=[{"label": "惊讶", "basis": "explicit", "evidence": "周航盯着沈宁，提醒他关门。", "narrative_frame": "current"}],
            attitudes=[{"target": "沈宁", "label": "提醒", "evidence": "周航盯着沈宁，提醒他关门。", "narrative_frame": "current"}]), CharacterFact(name="沈宁")],
        scene_contexts=[{"narrative_frame": "current", "environment": "下雨，窗边有把椅子", "environment_evidence": "雨落在屋顶上。"},
                        {"narrative_frame": "current", "environment": "雨落在屋顶上", "environment_evidence": "雨落在屋顶上。"}])
    cleaned = apply_deterministic_fixes(fact, body)
    assert len(cleaned.scene_contexts) == 1
    assert cleaned.scene_contexts[0].environment == "雨落在屋顶上"
    assert cleaned.characters[0].attitudes == []
    assert cleaned.characters[0].emotions[0].basis == "behavior"
    assert cleaned.characters[0].affect_review_needed


@pytest.mark.asyncio
async def test_personal_action_history_uses_actor_not_participant_order(monkeypatch):
    from app.services import memory_facts
    fact = ChapterFact(novel_id="qa", chapter_id=2, source_digest="verified",
        memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True, semantic_reviews=[], events=[
        EventFact(summary="沈宁为周航弹琴", type="社交", importance="high", actor="沈宁", participants=["周航", "沈宁"], narrative_frame="current"),
        EventFact(summary="旧记录主语不明", type="其他", importance="high", participants=["周航", "沈宁"])])
    async def load(*args, **kwargs): return [fact]
    monkeypatch.setattr(memory_facts, "_load_chapter_facts", load)
    assert await memory_facts.get_character_event_history(100, verified_only=True) == [{"name": "沈宁", "events": ["第2章 沈宁为周航弹琴"]}]


@pytest.mark.asyncio
@pytest.mark.parametrize("names", [[], ["", "  "]])
async def test_empty_person_filter_cannot_expand_to_all_character_histories(monkeypatch, names):
    from app.services import memory_facts

    async def unrelated_facts(*_args, **_kwargs):
        return [ChapterFact(novel_id="qa", chapter_id=2, events=[EventFact(
            summary="林悦拿走旧信", type="其他", importance="high", actor="林悦",
        )])]

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", unrelated_facts)
    assert await memory_facts.get_character_event_history(100, names=names) == []


@pytest.mark.asyncio
async def test_writing_anchors_with_no_matched_people_do_not_inject_unrelated_personal_actions(monkeypatch):
    from app.services import memory_facts
    from app.services.conversation_tools import anchors
    from src.db import entity_override_store

    async def no_values(*_args, **_kwargs):
        return []

    async def unrelated_facts(*_args, **_kwargs):
        return [ChapterFact(novel_id="qa", chapter_id=2, present_characters=[], events=[EventFact(
            summary="林悦拿走旧信", type="其他", importance="high", actor="林悦",
        )])]

    async def world(*_args, **_kwargs):
        return {"characters": [{"name": "林悦", "summary": "", "properties": {}}]}

    monkeypatch.setattr(anchors, "_build_blueprint_anchor", no_values)
    monkeypatch.setattr(memory_facts, "_load_chapter_facts", unrelated_facts)
    monkeypatch.setattr(memory_facts, "get_story_world_state", world)
    monkeypatch.setattr(entity_override_store, "load_overrides", no_values)
    core, main = await anchors._build_writing_anchors(100, "描写空走廊", "门外没有人", chapter_number=3)
    assert "林悦拿走旧信" not in core + main


def test_rejected_place_cannot_be_resurrected_as_relationship_or_event_person():
    fact = ChapterFact(novel_id="qa", chapter_id=1,
        characters=[CharacterFact(name="林涛"), CharacterFact(name="南山")],
        present_characters=["林涛", "南山"], locations=[LocationFact(name="南山", type="山")],
        relationships=[RelationshipFact(person_a="林涛", person_b="南山", relation_type="朋友", evidence="林涛来到南山。")],
        events=[EventFact(summary="林涛来到南山。", type="旅行", participants=["林涛", "南山"], actor="南山")])
    cleaned = FactValidator().validate(fact)
    assert [person.name for person in cleaned.characters] == ["林涛"]
    assert cleaned.relationships == []
    assert cleaned.events[0].participants == ["林涛"]
    assert cleaned.events[0].actor is None
    assert cleaned.presence_review_needed


def test_pending_ids_are_server_checked_and_compound_seed_can_be_refined():
    body = "他已经知道照片是周航拍的，却仍不知道谁把它放进箱子。"
    seed = ForeshadowingFact(name="照片来历", content="谁拍下照片，谁放进箱子？", seed_evidence=body,
                            canonical_id="qa:2:invented", payoff_of="qa:1:old")
    fact = ChapterFact(novel_id="qa", chapter_id=2, foreshadowing=[seed])
    candidates = {"qa:1:old": {"id": "qa:1:old", "name": "旧问题", "content": "旧问题是谁？", "source_chapter": 1, "source_digest": "v1"}}
    normalize_ids(fact, candidates)
    assert seed.canonical_id is None and seed.payoff_of is None
    apply_pending_updates(fact, [seed], [{"index": 0, "unanswered_questions": [{
        "name": "照片放置者", "question": "谁把照片放进箱子？", "canonical_id": None, "evidence": body,
    }]}], candidates, body)
    assert fact.foreshadowing[0].content == "谁把照片放进箱子？"
    assert fact.foreshadowing[0].canonical_id is None


def test_refinement_of_prior_candidate_preserves_original_identity_question():
    body = "箱子里的信仍然没人认领。"
    seed = ForeshadowingFact(name="新名字", content="猜测的后续问题", seed_evidence=body)
    fact = ChapterFact(novel_id="qa", chapter_id=3, foreshadowing=[seed])
    candidates = {"qa:1:信": {"name": "无主信", "content": "信是谁寄来的？", "source_chapter": 1, "source_digest": "v1"}}
    apply_pending_updates(fact, [seed], [{"index": 0, "unanswered_questions": [{
        "name": "模型改名", "question": "换成另一个问题", "canonical_id": "qa:1:信", "evidence": body,
    }]}], candidates, body)
    assert fact.foreshadowing[0].content == "信是谁寄来的？"
    assert fact.foreshadowing[0].canonical_id == "qa:1:信"


@pytest.mark.asyncio
async def test_factions_visitors_are_not_members_and_leave_updates_without_role(monkeypatch):
    from src.models.chapter_fact import OrgEventFact, CharacterLocationFact
    from src.services.visualization_service import factions
    fact = ChapterFact(novel_id="qa", chapter_id=2, locations=[LocationFact(name="青山社", type="门派")],
        characters=[CharacterFact(name="林涛", location_observations=[CharacterLocationFact(location="青山社", evidence="林涛来到青山社。", narrative_frame="current")])],
        org_events=[OrgEventFact(org_name="青山社", member="周航", role="弟子", action="加入"),
                    OrgEventFact(org_name="青山社", member="周航", action="离开")])
    async def load(*args, **kwargs): return [fact]
    async def aliases(*args, **kwargs):
        assert kwargs["chapter_end"] == 2
        return {"青山社": "人物同名别名"}
    monkeypatch.setattr(factions, "_load_facts_in_range", load)
    monkeypatch.setattr(factions, "build_alias_map", aliases)
    result = await factions.get_factions_data("qa", 1, 2)
    assert result["members"]["青山社"] == [{"person": "周航", "role": "弟子", "status": "离开"}]
    assert result["orgs"][0]["name"] == "青山社"


@pytest.mark.asyncio
async def test_memory_revision_changes_for_same_count_fact_correction(monkeypatch):
    from app.services import memory_facts
    from src.db import chapter_store, analysis_task_store
    from src.services import entity_aggregator, foreshadowing_service
    from src.services.entity_aggregator import chapter_facts
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[CharacterFact(name="林涛", appearance="受伤")])
    async def empty(*args, **kwargs): return []
    async def no_task(*args, **kwargs): return None
    async def facts(*args, **kwargs): return [fact]
    async def entities(*args, **kwargs): return [SimpleNamespace(type="person")]
    monkeypatch.setattr(chapter_store, "list_chapters", empty)
    monkeypatch.setattr(entity_aggregator, "get_all_entities", entities)
    monkeypatch.setattr(foreshadowing_service, "get_foreshadowing_list", empty)
    monkeypatch.setattr(chapter_facts, "_load_chapter_facts", facts)
    monkeypatch.setattr(analysis_task_store, "get_latest_task", no_task)
    monkeypatch.setattr(memory_facts, "_get_running_task", no_task)
    before = await memory_facts.get_memory_status(100)
    fact.characters[0].appearance = "伤势已稳定"
    after = await memory_facts.get_memory_status(100)
    assert before["total_entities"] == after["total_entities"]
    assert before["memory_revision"] != after["memory_revision"]


@pytest.mark.asyncio
async def test_failed_extraction_keeps_stage_trace_for_task_diagnostics(monkeypatch):
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor, ExtractionError
    from src.extraction.diagnostics import record
    extractor = ChapterFactExtractor(SimpleNamespace(model="test"))
    async def fail(*args, **kwargs):
        record("transport.content", "broken JSON")
        raise ExtractionError("parse failed")
    monkeypatch.setattr(extractor, "_extract", fail)
    with pytest.raises(ExtractionError) as caught:
        await extractor.extract("qa", 1, "source")
    stages = caught.value.extraction_trace["stages"]
    assert stages[0]["data"] == "broken JSON"
    assert stages[-1]["stage"] == "extractor.failed"
