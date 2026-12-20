"""A place mentioned in prose or a destination is not a confirmed visit."""
from src.extraction.character_locations import current_locations
from src.extraction.post_validate import apply_deterministic_fixes
from src.models.chapter_fact import ChapterFact, CharacterFact


def test_legacy_mentioned_places_do_not_become_visits():
    character = CharacterFact(name="陈宁", locations_in_chapter=["地下室", "医院"])
    assert current_locations(character) == []


def test_only_current_sourced_locations_feed_visit_consumers():
    body = "陈宁坐在值班室。他想起昨晚在地下室听到的声音。还差四公里才能到医院。"
    fact = ChapterFact(novel_id="qa", chapter_id=2, characters=[{
        "name": "陈宁", "location_observations": [
            {"location": "值班室", "evidence": "陈宁坐在值班室。", "narrative_frame": "current"},
            {"location": "地下室", "evidence": "他想起昨晚在地下室听到的声音。", "narrative_frame": "flashback"},
            {"location": "医院", "evidence": "还差四公里才能到医院。", "narrative_frame": "current"},
        ],
    }])
    result = apply_deterministic_fixes(fact, body)
    assert current_locations(result.characters[0]) == ["值班室"]
    assert result.characters[0].locations_in_chapter == ["值班室"]


def test_direction_to_a_destination_is_not_arrival():
    body = "陈宁往医院的方向走。"
    fact = ChapterFact(novel_id="qa", chapter_id=2, characters=[{
        "name": "陈宁", "location_observations": [{"location": "医院", "evidence": body,
                                                   "narrative_frame": "current"}],
    }])
    assert current_locations(apply_deterministic_fixes(fact, body).characters[0]) == []
