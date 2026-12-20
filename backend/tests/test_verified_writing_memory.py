"""Legacy or incomplete model records cannot become hard writing constraints."""
import pytest

from app.services import memory_facts
from src.models.chapter_fact import ChapterFact


@pytest.mark.asyncio
@pytest.mark.parametrize("version,complete", [(0, False), (3, False), (4, False)])
async def test_unreviewed_state_and_events_do_not_enter_hard_writing_queries(monkeypatch, version, complete):
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_digest="current-source",
        memory_contract_version=version, source_review_complete=complete, semantic_reviews=[],
        present_characters=["宁安"], characters=[{"name": "宁安", "appearance": "已经被判刑",
            "appearance_frame": "current", "appearance_evidence": "宁安想：自己可能被判刑。"}],
        events=[{"summary": "宁安已经入狱", "type": "其他", "importance": "high", "actor": "宁安"}])

    async def loaded(*_args, **_kwargs):
        return [fact]

    async def no_corrections(*_args, **_kwargs):
        return []

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", loaded)
    monkeypatch.setattr(memory_facts, "_load_fact_corrections", no_corrections)
    assert await memory_facts.get_character_conditions(1, verified_only=True) == []
    assert await memory_facts.get_character_event_history(1, verified_only=True) == []
    # Compatibility inspection is still available, rather than deleting paid data.
    assert (await memory_facts.get_character_conditions(1))[0]["condition"] == "已经被判刑"


@pytest.mark.asyncio
async def test_empty_condition_filter_is_not_all_people(monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("空人物筛选无需查询全书")

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", forbidden)
    assert await memory_facts.get_character_conditions(1, names=[]) == []


@pytest.mark.asyncio
async def test_strict_personal_history_uses_strict_loader_and_marks_missing_frame(monkeypatch):
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_digest='source',
        memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True, semantic_reviews=[],
        events=[{'summary': '宁安拿走旧信', 'type': '其他', 'importance': 'high', 'actor': '宁安'}])

    async def load(*args, **kwargs):
        assert kwargs['verified_only'] is True
        return [fact]

    monkeypatch.setattr(memory_facts, '_load_chapter_facts', load)
    assert await memory_facts.get_character_event_history(1, verified_only=True) == [
        {'name': '宁安', 'events': ['第1章 【时层待核】宁安拿走旧信']}
    ]


@pytest.mark.asyncio
async def test_verified_world_discards_old_events_relations_and_state_but_keeps_source_names(monkeypatch):
    from src.services import foreshadowing_service
    from app.services import foreshadow_sync

    old = ChapterFact(novel_id="1", chapter_id=1, source_digest="source",
        characters=[{"name": "宁安", "appearance": "已经被判刑", "appearance_frame": "current"}],
        relationships=[{"person_a": "宁安", "person_b": "林悦", "relation_type": "敌对"}],
        events=[{"summary": "宁安已经入狱", "type": "其他", "importance": "high", "actor": "宁安"}])

    async def facts(*_args, **_kwargs):
        return [old]

    async def empty(*_args, **_kwargs):
        return []

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", facts)
    monkeypatch.setattr(memory_facts, "_load_fact_corrections", empty)
    monkeypatch.setattr(foreshadowing_service, "get_foreshadowing_list", empty)
    monkeypatch.setattr(foreshadow_sync, "reconcile_with_blueprint", lambda _sid, fs, **_kwargs: fs)
    world = await memory_facts.get_story_world_state(1, verified_only=True)
    assert world["characters"][0]["name"] == "宁安"
    assert world["characters"][0]["summary"] == ""
    assert world["characters"][0]["properties"]["current_state"] == ""
    assert world["conflicts"] == world["recent_events"] == []
