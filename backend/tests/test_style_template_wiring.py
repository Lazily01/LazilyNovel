"""文风模板必须是单一权威，不能和建书文风包同时抢方向盘。"""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.services.chapter_contract import build_chapter_contract
from app.services.conversation_tools.writing._context import _style_sources


def test_selected_template_suppresses_creation_pack_style_sources():
    constraint = {
        "tone": "建书时的快节奏",
        "rules": ["每段不超过 120 字", "每章结尾留钩子"],
        "style_profile": {"recipe": "作者样章配方"},
        "params": {"dialogue_ratio": [0.35, 0.55], "para_max_chars": 120},
    }

    assert _style_sources(constraint, "【作者选中的文风模板】") == ("", "")
    note, profile = _style_sources(constraint, "")
    assert note == "建书时的快节奏"
    assert "作者样章配方" in profile
    assert "每段不超过 120 字" in profile


def test_style_contract_checks_are_skipped_when_template_is_selected():
    constraint = {
        "tone": "建书文风",
        "params": {"dialogue_ratio": [0.35, 0.55], "ending_type": "hook_dialogue"},
    }
    story = SimpleNamespace(
        style_constraint=json.dumps(constraint, ensure_ascii=False),
        style_template_id=30,
        length_type="long",
        perspective="third",
    )
    contract = build_chapter_contract(
        story_id=1,
        chapter_number=1,
        bp={"characters_state": [{"name": "林策"}]},
        bible={"protagonist": {"name": "林策"}},
        story=story,
    )
    assert not [item for item in contract.items if item.kind == "style_pack"]

    story.style_template_id = None
    contract_with_pack = build_chapter_contract(
        story_id=1,
        chapter_number=1,
        bp={"characters_state": [{"name": "林策"}]},
        bible={"protagonist": {"name": "林策"}},
        story=story,
    )
    assert [item for item in contract_with_pack.items if item.kind == "style_pack"]


def test_missing_template_content_falls_back_to_creation_pack_contract():
    """作品行还挂着模板 id，但模板被删/正文为空时不能同时丢掉建书包。"""
    constraint = {
        "tone": "建书文风",
        "params": {"dialogue_ratio": [0.35, 0.55]},
    }
    story = SimpleNamespace(
        style_constraint=json.dumps(constraint, ensure_ascii=False),
        style_template_id=30,
        length_type="long",
        perspective="third",
    )
    contract = build_chapter_contract(
        story_id=1,
        chapter_number=1,
        bp={"characters_state": [{"name": "林策"}]},
        bible={"protagonist": {"name": "林策"}},
        story=story,
        style_template_active=False,
    )
    assert [item for item in contract.items if item.kind == "style_pack"]
