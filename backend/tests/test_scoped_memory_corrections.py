from copy import deepcopy
import hashlib
import pytest

from app.services.scoped_memory_corrections import (
    ChapterCorrectionSource, apply_observation_corrections, apply_world_corrections,
    correction_key, describe_correction,
)


def source(chapter_id=30, number=3, digest="a" * 64):
    return ChapterCorrectionSource(1, chapter_id, number, digest)


def row(field="state", scope="chapter", text="已平复", **extra):
    return {"id": 7, "override_type": "fact_correction", "override_key": "chapter:30:example",
            "override_json": {"kind": "character", "entity_key": "角色甲", "scope": scope,
                "field": field, "corrected_text": text, "chapter_id": 30, "chapter_number": 3,
                "source_digest": "a" * 64, **extra}}


def world(state="受伤"):
    return {"characters": [{"name": "角色甲", "summary": state, "attributes": {"current_state": state},
                            "properties": {"current_state": state}}]}


def test_temporary_state_applies_only_to_same_chapter_and_source_version():
    correction = row()
    assert apply_world_corrections(world(), [correction], source())["characters"][0]["summary"] == "已平复"
    for other in (source(chapter_id=40, number=4), source(digest="b" * 64), None):
        result = apply_world_corrections(world("已和解"), [correction], other)
        assert result["characters"][0]["summary"] == "已和解"


def test_chapter_identity_survives_renumbering_without_leaking_to_replacement_chapter():
    assert apply_world_corrections(world(), [row()], source(number=8))["characters"][0]["summary"] == "已平复"
    assert apply_world_corrections(world(), [row()], source(chapter_id=80))["characters"][0]["summary"] == "受伤"


def test_permanent_author_setting_does_not_pin_current_emotion_or_state():
    result = apply_world_corrections(world("已和解"), [row(field="profile", scope="story", text="左利手")], source(chapter_id=40))
    character = result["characters"][0]
    assert character["properties"]["current_state"] == "已和解"
    assert character["author_settings"] == ["左利手"]


def test_author_attitude_replaces_only_its_target_and_is_not_forged_as_original_quote():
    automatic = {"角色甲": {"emotions": [], "attitudes": [
        {"target": "角色乙", "label": "敌意"}, {"target": "角色丙", "label": "信任"}]}}
    original = deepcopy(automatic)
    result = apply_observation_corrections(deepcopy(automatic), [row(field="attitude", text="善意", target="角色乙")], source())
    attitudes = result["角色甲"]["attitudes"]
    assert [o["label"] for o in attitudes] == ["信任", "善意"]
    assert attitudes[-1]["basis"] == "author" and attitudes[-1]["evidence"] == ""
    assert automatic == original
    assert apply_observation_corrections(deepcopy(automatic), [row(field="attitude", text="善意", target="角色乙")], source(chapter_id=40)) == automatic


def test_author_can_clear_an_unsupported_emotion_without_claiming_permanent_neutrality():
    entries = {"角色甲": {"emotions": [{"label": "冷漠"}], "attitudes": []}}
    result = apply_observation_corrections(entries, [row(field="emotion", operation="clear", text="")], source())
    assert result["角色甲"]["emotions"] == []
    assert result["角色甲"]["author_observation_notes"] == ["作者清除了本章情绪标签"]


def test_legacy_corrections_remain_readable_and_foreshadowing_key_is_not_truncated():
    old = {"id": 2, "override_key": "char:角色甲", "override_json": {"kind": "character", "corrected_text": "作者原有纠正"}}
    assert apply_world_corrections(world(), [old])["characters"][0]["summary"] == "作者原有纠正"
    foreshadowing = {"override_key": "fs:12:3:未解疑问", "override_json": {"kind": "foreshadowing", "corrected_text": "完整问题"}}
    assert describe_correction(foreshadowing)["key"] == "12:3:未解疑问"


def test_keys_distinguish_chapter_field_and_target_without_interpreting_name_punctuation():
    a = correction_key("character", "名字:带冒号", "chapter", "attitude", 30, "角色乙")
    assert a != correction_key("character", "名字:带冒号", "chapter", "attitude", 40, "角色乙")
    assert a != correction_key("character", "名字:带冒号", "chapter", "attitude", 30, "角色丙")
    assert a != correction_key("character", "名字:带冒号", "chapter", "emotion", 30)


def test_invalid_or_retired_records_cannot_turn_into_global_state_overrides():
    for bad in (row(scope="invalid"), row(scope="story"), row(superseded_by=9), row(field="attitude", target="")):
        assert describe_correction(bad) is None
        assert apply_world_corrections(world(), [bad], source()) == world()


@pytest.mark.asyncio
async def test_save_binds_to_owned_source_and_saves_after_version_check(monkeypatch):
    from app.services import memory_facts
    from src.db import entity_override_store
    saved = []

    async def current_source(*_args, **_kwargs):
        return ChapterCorrectionSource(1, 30, 3, "a" * 64, "正文", "<p>正文</p>")

    async def save(**kwargs):
        saved.append(kwargs)
        return 7

    monkeypatch.setattr(memory_facts, "_correction_source", current_source)
    monkeypatch.setattr(entity_override_store, "save_override", save)
    result = await memory_facts.save_fact_correction(1, "character", "角色甲", "善意",
        scope="chapter", field="attitude", target="角色乙", chapter_id=30,
        expected_source_digest="a" * 64)
    assert result["correction_id"] == 7
    assert saved[0]["expected_source"] == (1, 30, "a" * 64)
    assert saved[0]["override_json"]["source_digest"] == "a" * 64
    with pytest.raises(ValueError, match="正文已改变"):
        await memory_facts.save_fact_correction(1, "character", "角色甲", "善意",
            scope="chapter", field="attitude", target="角色乙", chapter_id=30,
            expected_source_digest="b" * 64)
    assert len(saved) == 1


@pytest.mark.asyncio
async def test_missing_or_cross_story_source_cannot_save_chapter_correction(monkeypatch):
    from app.services import memory_facts

    async def missing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(memory_facts, "_correction_source", missing)
    with pytest.raises(ValueError, match="尚无正文"):
        await memory_facts.save_fact_correction(1, "character", "角色甲", "平静",
            scope="chapter", field="emotion", chapter_id=30, expected_source_digest="a" * 64)


@pytest.mark.asyncio
async def test_ui_and_writing_hints_share_source_checked_author_observations(monkeypatch):
    from app.services import memory_facts
    from src.models.chapter_fact import ChapterFact
    content = "<p>角色甲没有把钥匙交给角色乙。</p>"
    plain = "角色甲没有把钥匙交给角色乙。"
    digest = hashlib.sha256(plain.encode()).hexdigest()
    fact = ChapterFact(novel_id="1", chapter_id=3, source_digest=digest,
        present_characters=["角色甲"], characters=[{
            "name": "角色甲", "emotions": [], "attitudes": [{
                "target": "角色乙", "label": "戒备", "evidence": plain,
                "narrative_frame": "current", "basis": "behavior"}]}])

    async def current_source(*_args, **_kwargs):
        return ChapterCorrectionSource(1, 30, 3, digest, plain, content)

    async def loaded_fact(*_args, **_kwargs):
        return fact

    async def corrections(*_args, **_kwargs):
        return [row(field="attitude", target="角色乙", text="善意", source_digest=digest)]

    monkeypatch.setattr(memory_facts, "_correction_source", current_source)
    monkeypatch.setattr(memory_facts, "get_chapter_memory_fact", loaded_fact)
    monkeypatch.setattr(memory_facts, "_load_fact_corrections", corrections)
    entries = await memory_facts.get_chapter_observation_entries(1, 3, fact=fact, content=content, chapter_id=30)
    hints = await memory_facts.get_chapter_affect_hints(1, 3)
    assert entries["角色甲"]["attitudes"][0]["basis"] == "author"
    assert entries["角色甲"]["attitudes"][0]["label"] == "善意"
    assert hints[0]["attitudes"] == entries["角色甲"]["attitudes"]
    assert fact.characters[0].attitudes[0].label == "戒备"
