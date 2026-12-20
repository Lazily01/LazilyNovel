"""单章 8 字段结构化设计卡（blueprint_service._chapter_card）测试。"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.exceptions import Conflict
from app.services.blueprint_service import (
    extract_chapter_card,
    format_chapter_card_for_prompt,
    generate_chapter_card,
    has_chapter_card,
    save_chapter_card,
)


def _sample_bp(length_type: str = "long", version: int = 2) -> dict:
    ch1 = {
        "number": 1,
        "name": "失忆的客人",
        "summary": "林晚接待自称失忆的客人。",
        "role": "开局立悬念",
    }
    ch2 = {"number": 2, "name": "碎表", "summary": "客人留下停在三点十分的怀表。"}
    ch3 = {"number": 3, "name": "地下诊室", "summary": "林晚发现诊所下面另有一层暗室。"}
    if length_type == "long":
        acts = [{"name": "第一卷", "range": [1, 3], "volumes": [{"name": "卷一", "chapters": [ch1, ch2, ch3]}]}]
    else:
        acts = [{"name": "全篇", "range": [1, 3], "chapters": [ch1, ch2, ch3]}]
    return {
        "version": version,
        "length_type": length_type,
        "acts": acts,
        "characters_state": [{"name": "林晚", "role": "主角", "state": "值夜班"}],
        "rules": ["不可强行改写核心记忆"],
    }


def test_extract_and_format_chapter_card_backward_compatible():
    assert has_chapter_card({"number": 1, "name": "旧章"}) is False
    empty = extract_chapter_card({"number": 1})
    assert empty["key_events"] == []
    assert empty["must_avoid"] == []
    assert empty["role"] == ""

    rich = {
        "role": "开局立悬念",
        "pov_character": "林晚",
        "purpose": "建立诊所异常感",
        "start_state": "平静值班",
        "end_state": "怀疑来客身份",
        "key_events": ["客人递出旧病历", "病历签名与院长笔迹一致"],
        "must_avoid": ["不要在本章揭开地下诊室真相"],
        "suspense_hook": "门外传来第二阵敲门声",
    }
    assert has_chapter_card(rich) is True
    rendered = format_chapter_card_for_prompt(rich)
    assert "开局立悬念" in rendered
    assert "平静值班 → 怀疑来客身份" in rendered
    assert "不要在本章揭开地下诊室真相" in rendered


def test_save_chapter_card_optimistic_lock_and_flat_shape():
    bp = _sample_bp(length_type="short", version=3)
    saved: dict = {}

    def fake_get(_db, _sid):
        return bp

    def fake_save(_db, _sid, payload, *, base_version=None):
        assert base_version == 3
        saved["bp"] = payload
        return 4

    with (
        patch("app.services.blueprint_service._chapter_card.get_story_blueprint", side_effect=fake_get),
        patch("app.services.blueprint_service._chapter_card.save_story_blueprint", side_effect=fake_save),
    ):
        with pytest.raises(Conflict):
            save_chapter_card(None, 1, 1, {"role": "覆盖"}, base_version=2)

        ver, card = save_chapter_card(
            None,
            1,
            1,
            {
                "role": "冲突升级",
                "key_events": "推门对峙；亮出账本",
                "must_avoid": ["禁止提前揭露内鬼"],
                "unknown_field": "should be dropped",
            },
            base_version=3,
        )
    assert ver == 4
    assert card["role"] == "冲突升级"
    assert card["key_events"] == ["推门对峙", "亮出账本"]
    assert "unknown_field" not in saved["bp"]["acts"][0]["chapters"][0]


@pytest.mark.asyncio
async def test_generate_chapter_card_fills_missing_only_and_includes_upcoming_guard():
    bp = _sample_bp(length_type="long", version=2)
    captured: dict = {}

    async def fake_complete(messages, cfg, **kwargs):
        captured["kwargs"] = kwargs
        captured["user_payload"] = json.loads(messages[1]["content"])
        return json.dumps({
            "role": "AI 不应覆盖已有定位",
            "pov_character": "林晚",
            "purpose": "引入停摆怀表线索",
            "start_state": "以为只是普通失眠客",
            "end_state": "确认对方来意不善",
            "key_events": ["客人出示旧收据", "林晚核对编号发现异常"],
            "must_avoid": ["不要提前写出地下诊室"],
            "suspense_hook": "收据背面的日期竟在明天",
        }, ensure_ascii=False)

    with (
        patch("app.services.blueprint_service._chapter_card.get_story_blueprint", return_value=bp),
        patch("app.services.blueprint_service._chapter_card.save_story_blueprint", return_value=3),
        patch("app.services.blueprint_service._chapter_card._collect_outline_text", return_value="大纲"),
        patch("app.services.blueprint_service._chapter_card.complete_chat", new=AsyncMock(side_effect=fake_complete)),
    ):
        res = await generate_chapter_card(None, 1, 1, SimpleNamespace(model="test"), fill_missing_only=True)

    assert res is not None
    assert res["version"] == 3
    assert res["card"]["role"] == "开局立悬念"
    assert "role" not in res["filled_fields"]
    assert "pov_character" in res["filled_fields"]
    assert captured["kwargs"]["disable_reasoning"] is False
    upcoming = captured["user_payload"]["upcoming_chapters_spoiler_guard"]
    assert [u["number"] for u in upcoming] == [2, 3]
