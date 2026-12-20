"""在场人物与提及人物必须是两个不同的抽取事实。"""
from __future__ import annotations


def test_presence_field_is_optional_for_legacy_but_required_in_new_extraction_schema():
    from src.extraction.chapter_fact_extractor.schema import _build_extraction_schema
    from src.models.chapter_fact import ChapterFact

    legacy = ChapterFact(chapter_id=1, novel_id="131", characters=[{"name": "哥哥"}])
    assert legacy.present_characters is None
    schema = _build_extraction_schema()
    assert "present_characters" in schema["required"]
    assert schema["properties"]["present_characters"]["type"] == "array"


def test_segment_merge_preserves_and_deduplicates_explicit_presence():
    from src.extraction.chapter_fact_extractor.chunking import _merge_chapter_facts
    from src.models.chapter_fact import ChapterFact

    first = ChapterFact(
        chapter_id=1, novel_id="131", characters=[{"name": "秦岚"}],
        present_characters=["秦岚"],
    )
    second = ChapterFact(
        chapter_id=1, novel_id="131", characters=[{"name": "秦岚"}, {"name": "老陈"}],
        present_characters=["秦岚", "老陈"],
    )
    merged = _merge_chapter_facts([first, second], "131", 1)
    assert merged.present_characters == ["秦岚", "老陈"]


def test_validator_keeps_presence_aligned_with_corrected_character_names():
    from src.extraction.fact_validator.validator import FactValidator
    from src.models.chapter_fact import ChapterFact

    validator = FactValidator()
    validator.set_name_corrections({"愣子": "二愣子"})
    fact = ChapterFact(
        chapter_id=1, novel_id="131",
        characters=[{"name": "愣子", "new_aliases": ["小愣"]}, {"name": "哥哥"}],
        present_characters=["愣子", "小愣", "哥哥", "不存在的人"],
    )
    cleaned = validator.validate(fact)
    assert cleaned.present_characters == ["二愣子", "哥哥"]
    assert {character.name for character in cleaned.characters} == {"二愣子", "哥哥"}
