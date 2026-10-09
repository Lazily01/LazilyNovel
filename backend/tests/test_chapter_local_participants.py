"""Concrete unnamed actors survive without becoming cross-chapter identities."""
import hashlib
import pytest

from src.models.chapter_fact import ChapterFact, CharacterFact, EventFact, SceneContextFact
from src.extraction.fact_validator import FactValidator
from src.extraction.name_resolver import NameResolver
from app.services.writing_context import chapter_local_characters


def extracted(number=10, name="司机"):
    body = "司机从驾驶座下来，走到桥头。"
    fact = ChapterFact(novel_id="qa", chapter_id=number, source_digest=hashlib.sha256(body.encode()).hexdigest(),
        present_characters=[name], characters=[CharacterFact(name=name, new_aliases=["姓陈"],
            location_observations=[{"location": "桥头", "evidence": body, "narrative_frame": "current"}],
            emotions=[{"label": "平静", "evidence": body, "narrative_frame": "current"}])],
        events=[EventFact(summary=body, actor=name, participants=[name], type="旅行", evidence=body, narrative_frame="current")])
    return body, fact


def test_unnamed_actor_is_preserved_shown_and_not_accumulated_as_permanent_alias():
    body, fact = extracted()
    cleaned = FactValidator().validate(fact)
    assert cleaned.characters == []
    assert len(cleaned.local_participants) == 1
    assert cleaned.local_participants[0].name == "司机（第10章未实名）"
    assert cleaned.events[0].actor == "司机（第10章未实名）"
    assert not cleaned.presence_review_needed
    rows = chapter_local_characters(body, cleaned)
    assert rows[0]["display_name"] == "司机"
    assert rows[0]["role_tag"] == "未实名"
    assert rows[0]["local_evidence"] == body
    assert chapter_local_characters("正文换了", cleaned) == []
    resolver = NameResolver()
    resolver.accumulate_from_chapter(cleaned)
    assert resolver.mapping_count == 0
    again = FactValidator().validate(cleaned)
    assert again.characters == [] and len(again.local_participants) == 1


def test_same_occupation_in_different_chapters_has_distinct_reference_and_no_global_merge():
    _, first = extracted(10)
    _, second = extracted(11)
    first, second = FactValidator().validate(first), FactValidator().validate(second)
    assert first.events[0].actor != second.events[0].actor
    assert not first.characters and not second.characters


def test_crowd_pronoun_and_mention_only_are_not_new_individuals():
    for name in ("众人", "他们", "一群士兵", "那人"):
        _, fact = extracted(name=name)
        assert FactValidator().validate(fact).local_participants == []
    _, fact = extracted()
    fact.characters[0].location_observations = []
    fact.events[0].narrative_frame = "reported"
    assert FactValidator().validate(fact).local_participants == []


def test_null_optional_scene_dimensions_do_not_invalidate_good_facts():
    scene = SceneContextFact(time=None, location=None, environment=None, location_evidence=None)
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[CharacterFact(name="周航")], scene_contexts=[scene])
    assert fact.characters[0].name == "周航"
    assert scene.time == scene.location == scene.environment == scene.location_evidence == ""


@pytest.mark.asyncio
async def test_null_scene_reaches_real_parser_without_a_paid_retry():
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.infra.llm_client import LlmUsage
    class Client:
        calls = 0
        async def generate(self, **kwargs):
            self.calls += 1
            return {"characters": [{"name": "周航"}], "present_characters": ["周航"],
                    "scene_contexts": [{"narrative_frame": "current", "location": None,
                                        "environment": None, "time": None}]}, LlmUsage()
    client = Client()
    fact, _ = await ChapterFactExtractor(client)._call_and_parse("system", "prompt", "qa", 1, source_text="周航站着。")
    assert client.calls == 1
    assert fact.characters[0].name == "周航"
