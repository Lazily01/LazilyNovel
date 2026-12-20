"""建书访谈的收口、流式提取与标签口径。"""
from __future__ import annotations

import json

from app.services import story_interview


def test_extract_streaming_reply_partial_json():
    assert story_interview.extract_streaming_reply('{"reply": "第一行\\n第二') == "第一行\n第二"


def test_extract_streaming_reply_handles_escaped_quotes():
    raw = '{"reply": "他说：\\"走\\"。"}'
    assert story_interview.extract_streaming_reply(raw) == '他说："走"。'


def test_extract_streaming_reply_drops_incomplete_escape():
    assert story_interview.extract_streaming_reply('{"reply": "第一行\\') == "第一行"


def test_extract_streaming_reply_ignores_code_fence():
    raw = '```json\n{"reply": "hi"}\n```'
    assert story_interview.extract_streaming_reply(raw) == "hi"


def test_parse_reply_keeps_options_when_model_prematurely_done():
    raw = json.dumps(
        {
            "reply": "还差主角",
            "options": [{"text": "陈默", "hint": "夜班医生"}],
            "stage": "protagonist",
            "bible_patch": {},
            "done": True,
        },
        ensure_ascii=False,
    )
    parsed = story_interview.parse_reply(raw)
    assert parsed["done"] is True
    assert parsed["options"] == [{"text": "陈默", "hint": "夜班医生"}]


def test_finalize_turn_closes_only_when_all_four_fields_are_settled():
    parsed = {
        "reply": "那他怕什么？",
        "options": [{"text": "怕再救错人", "hint": ""}],
        "stage": "conflict",
        "bible_patch": {},
        "done": True,
    }
    partial = story_interview.finalize_turn(parsed, {"protagonist": "陈默"})
    assert partial["done"] is False
    assert partial["stage"] == "conflict"
    assert partial["options"] == parsed["options"]
    assert partial["missing"] == ["motivation", "core_conflict", "opening_hook"]

    complete = story_interview.finalize_turn(
        parsed,
        {
            "protagonist": "陈默，夜班急诊科医生",
            "motivation": "想证明自己还能救人",
            "core_conflict": "救活的人本不该活，家属追责",
            "opening_hook": "值班表上名字被划掉",
        },
    )
    assert complete["done"] is True
    assert complete["stage"] == "land"
    assert complete["options"] == []
    assert complete["missing"] == []
    assert "开始写书" in complete["reply"]
    assert "陈默，夜班急诊科医生" in complete["reply"]


def test_finalize_turn_force_done_after_turn_cap_does_not_pretend_all_four_are_set():
    parsed = {
        "reply": "还差冲突和开场",
        "options": [{"text": "继续问", "hint": ""}],
        "stage": "conflict",
        "bible_patch": {},
        "done": False,
    }
    forced = story_interview.finalize_turn(
        parsed,
        {"protagonist": "陈默", "motivation": "想救人"},
        force_done=True,
    )
    assert forced["done"] is True
    assert forced["options"] == []
    assert forced["missing"] == ["core_conflict", "opening_hook"]
    assert "先按现在定下的开写" in forced["reply"]
    assert "还差：核心冲突、开场" in forced["reply"]


def test_user_turn_cap_counts_history_and_current_message():
    history = [{"role": "user", "content": f"答{i}"} for i in range(5)]
    assert story_interview.user_turn_count(history) == 5
    assert story_interview.should_force_done(history) is False
    assert story_interview.should_force_done(history, "再答一次") is True


def test_tag_block_uses_readable_labels():
    messages = story_interview.build_messages(
        tags={
            "title": "夜班",
            "genre": "悬疑",
            "era": "现代",
            "plots": ["家庭"],
            "moods": ["甜宠"],
            "length_type": "long",
            "perspective": "third",
            "audience": "female",
        },
        history=[],
        message="",
        stage="idea",
    )
    context = messages[1]["content"]
    assert "篇幅：长篇" in context
    assert "视角：第三人称" in context
    assert "读者：女频" in context
    assert "视角：third" not in context
