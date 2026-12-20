"""Affect follows source/chapter/target changes, not moral alignment or role."""
import hashlib

import pytest

from app.services.writing_context import chapter_character_observations, character_role_tags, character_profile_tags
from src.extraction.post_validate import apply_deterministic_fixes
from src.extraction.chapter_fact_extractor.chunking import _merge_chapter_facts
from src.models.chapter_fact import ChapterFact


def fact(number, text, emotion, attitude):
    return ChapterFact(novel_id="qa", chapter_id=number,
        source_digest=hashlib.sha256(text.encode()).hexdigest(), present_characters=["周航", "沈宁"],
        characters=[{"name": "周航", "emotions": [{"label": emotion, "evidence": text,
                       "narrative_frame": "current", "basis": "explicit"}],
                     "attitudes": [{"target": "沈宁", "label": attitude, "evidence": text,
                       "narrative_frame": "current", "basis": "behavior"}]},
                    {"name": "沈宁", "emotions": [], "attitudes": []}])


def test_chapter_affect_changes_without_changing_author_identity_or_profile():
    first_text = "周航紧张地盯着沈宁：我还不信你。"
    second_text = "周航终于放松下来，对沈宁笑道：先坐下，我给你倒水。"
    first = chapter_character_observations(first_text, fact(1, first_text, "紧张", "戒备"))
    second = chapter_character_observations(second_text, fact(2, second_text, "放松", "关心"))
    assert first["周航"]["emotions"][0]["label"] == "紧张"
    assert second["周航"]["emotions"][0]["label"] == "放松"
    assert first["周航"]["attitudes"][0]["target"] == second["周航"]["attitudes"][0]["target"] == "沈宁"
    assert second["周航"]["attitudes"][0]["label"] == "关心"
    profiles = '{"characters":[{"name":"周航","roleType":"secondary","tag":"冷漠"}]}'
    assert character_role_tags(profiles, {}) == {"周航": "配角"}
    assert character_profile_tags(profiles) == {"周航": ["冷漠"]}
    assert chapter_character_observations("新版本原文", fact(2, second_text, "放松", "关心")) == {}


def test_only_this_chapter_current_observations_are_exposed():
    text = "周航现在很平静，想起昨夜的恐惧，还打算明天跟沈宁和解。"
    current = fact(3, text, "平静", "友善")
    from src.models.chapter_fact import CharacterEmotionFact, CharacterAttitudeFact
    current.characters[0].emotions.append(CharacterEmotionFact(label="恐惧", evidence=text,
                                                              narrative_frame="flashback"))
    current.characters[0].attitudes = [CharacterAttitudeFact(target="沈宁", label="和解", evidence=text,
                                                           narrative_frame="planned")]
    result = chapter_character_observations(text, current)
    assert [item["label"] for item in result["周航"]["emotions"]] == ["平静"]
    assert result["周航"]["attitudes"] == []


def test_moral_roles_fabricated_quotes_and_unknown_targets_do_not_become_affect():
    text = "周航握住门把，沈宁在旁边等着。"
    current = fact(3, text, "好人", "朋友")
    from src.models.chapter_fact import CharacterEmotionFact, CharacterAttitudeFact
    current.characters[0].emotions.append(CharacterEmotionFact(label="愤怒", evidence="他怒吼起来。",
                                                              narrative_frame="current"))
    current.characters[0].attitudes.append(CharacterAttitudeFact(target="未知主角", label="关心",
                                                                evidence=text, narrative_frame="current"))
    cleaned = apply_deterministic_fixes(current, text)
    assert cleaned.characters[0].emotions == []
    assert cleaned.characters[0].attitudes == []


def test_segment_merge_keeps_affect_changes_and_source_quotes():
    first = fact(3, "周航紧张地看着沈宁。", "紧张", "戒备")
    last = fact(3, "周航终于放松下来，对沈宁笑了。", "放松", "友善")
    merged = _merge_chapter_facts([first, last], "qa", 3)
    assert [item.label for item in merged.characters[0].emotions] == ["紧张", "放松"]
    assert [item.label for item in merged.characters[0].attitudes] == ["戒备", "友善"]
    assert merged.characters[0].attitudes[-1].evidence == "周航终于放松下来，对沈宁笑了。"


def test_source_guards_remove_reported_clock_and_departure_as_current_place():
    text = "护士说父亲凌晨醒过一次。他从南岭回来，现在在车站。"
    current = ChapterFact(novel_id="qa", chapter_id=3, scene_contexts=[
        {"narrative_frame": "current", "time": "凌晨", "time_evidence": "护士说父亲凌晨醒过一次。"},
        {"narrative_frame": "current", "location": "南岭", "location_evidence": "他从南岭回来，现在在车站。"}])
    assert apply_deterministic_fixes(current, text).scene_contexts == []
    now = "护士说现在是凌晨。"
    current = ChapterFact(novel_id="qa", chapter_id=3, scene_contexts=[
        {"narrative_frame": "current", "time": "凌晨", "time_evidence": now}])
    assert apply_deterministic_fixes(current, now).scene_contexts[0].time == "凌晨"
