from __future__ import annotations

from app.utils.chapter_truncate import prepare_graph_chapters, smart_truncate_graph
from app.services.dynamic_ontology import _combine_extraction_instructions
from app.services.graph_ontology import NOVEL_EXTRACTION_INSTRUCTIONS


def test_graph_preparation_keeps_all_chapters_and_full_content():
    chapters = [
        {"index": i, "title": f"第{i + 1}章", "content": f"正文-{i}-" + "x" * 5000}
        for i in range(60)
    ]

    prepared = prepare_graph_chapters(chapters)

    assert len(prepared) == len(chapters)
    assert [chapter["index"] for chapter in prepared] == list(range(60))
    assert [chapter["content"] for chapter in prepared] == [chapter["content"] for chapter in chapters]


def test_legacy_graph_truncate_name_does_not_drop_middle_chapters():
    chapters = [
        {"index": i, "title": f"第{i + 1}章", "content": f"内容{i}"}
        for i in range(60)
    ]

    prepared = smart_truncate_graph(chapters)

    assert len(prepared) == 60
    assert prepared[30]["content"] == "内容30"


def test_dynamic_instructions_keep_base_extraction_guards():
    combined = _combine_extraction_instructions("悬疑作品重点关注线索链和时间线")

    assert "禁止一律用 RELATES_TO" in combined
    assert "关系目标必须真实" in combined
    assert "悬疑作品重点关注线索链和时间线" in combined
    assert _combine_extraction_instructions(NOVEL_EXTRACTION_INSTRUCTIONS) == NOVEL_EXTRACTION_INSTRUCTIONS
