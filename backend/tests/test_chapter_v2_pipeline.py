"""v2 写章流水线（短细纲 / 精简直出 / 举证审稿 / 单段 Diff）测试。"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services import chapter_v2_pipeline as v2


def _mock_ctx() -> dict:
    return {
        "story_id": 10,
        "chapter_id": 101,
        "chapter_number": 2,
        "content_version": 1,
        "title": "碎表",
        "genre": "悬疑",
        "perspective": "third",
        "premise": "记忆诊所夜班怪事。",
        "summary": "林晚查验客人留下的怀表，发现表盖里刻着自己父亲的名字。",
        "card": {
            "role": "线索推进",
            "pov_character": "林晚",
            "purpose": "将怀表与主角身世挂钩",
            "start_state": "以为怀表只是普通遗物",
            "end_state": "确认有人故意引导自己",
            "key_events": ["打开表盖", "发现父亲刻字"],
            "must_avoid": ["不要提前揭露地下诊室"],
            "suspense_hook": "手机收到陌生号码发的同款表盘照片",
        },
        "card_text": "- 本章定位：线索推进\n- 关键事件：打开表盖；发现父亲刻字",
        "prev_node_summary": "客人留下怀表离开。",
        "prev_text": "客人走后，林晚把那块停在三点十分的铜怀表锁进了前台抽屉，左手仍缠着纱布。",
        "upcoming_preview": "- 第3章《地下诊室》：林晚发现诊所下面另有一层暗室。",
        "characters_text": "- 林晚（主角）：值夜班",
        "world_rules": "- 不可强行改写核心记忆",
        "style_note": "dialogue_ratio=0.35-0.55\nsimile_per_1000=0-3\n叙述克制，少做总结。",
        "target_words": 2000,
        "canon_names": ["林晚", "顾沉舟"],
        "existing_body": "",
    }


def test_slim_writer_prompt_has_no_goodhart_quotas():
    assert len(v2._SLIM_WRITER_SYSTEM) <= 1200
    for banned in ("dialogue_ratio", "simile_per_1000", "至少", "不超过 3 个"):
        assert banned not in v2._SLIM_WRITER_SYSTEM
    assert "dialogue_ratio" not in v2._strip_quota_lines("dialogue_ratio=0.3-0.5\n保持冷峻")
    assert "保持冷峻" in v2._strip_quota_lines("dialogue_ratio=0.3-0.5\n保持冷峻")
    assert v2._bounded_thinking_extra(SimpleNamespace(capabilities={"thinking_enabled_ok": True}), 1024) == {
        "thinking": {"type": "enabled", "budget_tokens": 1024}
    }
    assert v2._bounded_thinking_extra(SimpleNamespace(capabilities={"thinking_enabled_ok": False}), 1024) is None
    assert v2._bounded_thinking_extra(SimpleNamespace(capabilities=None), 1024) is None


def test_normalize_short_outline_caps_at_six_and_normalizes_tags():
    raw = [{"tag": "未知标签", "text": f"要点 {i}"} for i in range(8)]
    out = v2.normalize_short_outline(raw)
    assert len(out) == 6
    assert all(item["tag"] == "行动转折" for item in out)


def test_hygiene_warnings_only_checks_objective_artifacts():
    body = "“门没锁。\n\n这一段是重复的长段落内容用于测试完全重复块检测逻辑。\n\n这一段是重复的长段落内容用于测试完全重复块检测逻辑。\n\n林晚盯着沉舟留下的纸条没有说话"
    warns = v2.hygiene_warnings_for_v2(body, target_words=2000, canon_names=["林晚", "顾沉舟"])
    codes = {w["code"] for w in warns}
    assert "unclosed_quote" in codes
    assert "duplicate_block" in codes
    assert "possible_truncation" in codes
    assert "short_draft" in codes
    assert "name_check" in codes


@pytest.mark.asyncio
async def test_review_chapter_evidence_verifies_quotes_and_drops_hallucinations():
    chapter_text = (
        "林晚甩开左手纱布，用完好如初的左手稳稳拧开怀表表盖。\n\n"
        "表盖内侧刻着一行细小的字：林志明。"
    )
    fake_reply = json.dumps({
        "summary": "发现 1 处伤情连续性冲突",
        "findings": [
            {
                "category": "continuity",
                "severity": "error",
                "title": "左手伤情矛盾",
                "quote": "用完好如初的左手稳稳拧开怀表表盖",
                "description": "上一章结尾左手仍缠着纱布，本章无愈合依据。",
                "suggestion": "改为右手操作，或保留左手不便的动作细节。",
            },
            {
                "category": "continuity",
                "severity": "error",
                "title": "幻觉引用",
                "quote": "这句在原文里根本不存在",
                "description": "应被过滤。",
                "suggestion": "无",
            },
        ],
    }, ensure_ascii=False)

    with patch.object(v2, "complete_chat", new=AsyncMock(return_value=fake_reply)):
        res = await v2.review_chapter_evidence(_mock_ctx(), chapter_text, SimpleNamespace(model="test"))

    assert res["dropped_unverified"] == 1
    assert len(res["findings"]) == 1
    assert res["findings"][0]["verified"] is True
    assert res["findings"][0]["severity"] == "error"


@pytest.mark.asyncio
async def test_review_chapter_evidence_returns_pass_when_clean():
    chapter_text = "林晚用右手按住怀表，表盖弹出一条缝隙。里面刻着一个熟悉的姓氏，她呼吸一顿，慢慢合上了表盖。"
    fake_reply = json.dumps({"summary": "未检出明显客观矛盾", "findings": []}, ensure_ascii=False)
    with patch.object(v2, "complete_chat", new=AsyncMock(return_value=fake_reply)):
        res = await v2.review_chapter_evidence(_mock_ctx(), chapter_text, SimpleNamespace(model="test"))
    assert len(res["findings"]) == 1
    assert res["findings"][0]["severity"] == "pass"


@pytest.mark.asyncio
async def test_refine_paragraph_for_finding_targets_single_paragraph():
    chapter_text = (
        "夜色沉得很深，走廊灯管发出低微嗡鸣。\n\n"
        "林晚用完好如初的左手拧开表盖，看到父亲名字。\n\n"
        "就在这时，手机屏幕亮了起来。"
    )
    with patch.object(
        v2,
        "complete_chat",
        new=AsyncMock(return_value="林晚借着缠着纱布的左手抵住表壳，用右手一点点抠开表盖，看到父亲名字。"),
    ):
        diff = await v2.refine_paragraph_for_finding(
            _mock_ctx(),
            chapter_text,
            quote="用完好如初的左手拧开表盖",
            description="上一章左手受伤缠纱布",
            suggestion="改为左手辅助、右手发力",
            cfg=SimpleNamespace(model="test"),
        )
    assert diff["paragraph_index"] == 1
    assert diff["before"] == "林晚用完好如初的左手拧开表盖，看到父亲名字。"
    assert "缠着纱布" in diff["after"]


@pytest.mark.asyncio
async def test_refine_paragraph_for_finding_expands_connected_next_paragraph():
    chapter_text = (
        "林晚拾起照片翻开。\n\n"
        "那个女人的轮廓，和她几乎一样。\n\n"
        "不是像。是几乎一样。\n\n"
        "她慢慢把照片反扣回桌上。"
    )
    fake_json = json.dumps({
        "include_prev": False,
        "include_next": True,
        "after": "照片背面写着“苏禾”二字，她的指尖突然发凉。",
    }, ensure_ascii=False)
    with patch.object(v2, "complete_chat", new=AsyncMock(return_value=fake_json)):
        diff = await v2.refine_paragraph_for_finding(
            _mock_ctx(),
            chapter_text,
            quote="那个女人的轮廓，和她几乎一样。",
            description="提前揭示容貌一致",
            suggestion="保留留白",
            cfg=SimpleNamespace(model="test"),
        )
    assert diff["span_paragraphs"] == 2
    assert diff["include_next"] is True
    assert "不是像。是几乎一样。" in diff["before"]
    assert "苏禾" in diff["after"]


def test_story_interview_maps_motif_and_hard_rule():
    from app.services.story_interview import bible_for_bootstrap, parse_reply

    parsed = parse_reply(json.dumps({
        "reply": "记住了。",
        "options": [],
        "stage": "land",
        "bible_patch": {
            "protagonist": "记忆修复师",
            "motif_prop": "写满涂黑日期的日记本",
            "hard_rule": "每次修复他人必须支付一段自身记忆",
            "cost": "会永久遗忘重要的人",
        },
        "done": True,
    }, ensure_ascii=False))
    assert parsed["bible_patch"]["motif_prop"] == "写满涂黑日期的日记本"
    bible = bible_for_bootstrap(parsed["bible_patch"])
    assert bible["motif_prop"] == "写满涂黑日期的日记本"
    assert any("支付一段自身记忆" in r for r in bible["world_rules"])


@pytest.mark.asyncio
async def test_generate_short_outline_uses_reasoning_and_returns_bullets():
    captured: dict = {}

    async def fake_complete(messages, cfg, **kwargs):
        captured["kwargs"] = kwargs
        return json.dumps({
            "items": [
                {"tag": "原目标", "text": "查验怀表线索"},
                {"tag": "前文完成", "text": "客人已离开，勿重复告别"},
                {"tag": "避让提示", "text": "不要提前揭露地下诊室"},
            ]
        }, ensure_ascii=False)

    with patch.object(v2, "complete_chat", new=AsyncMock(side_effect=fake_complete)):
        items = await v2.generate_short_outline(_mock_ctx(), SimpleNamespace(model="test"))
    assert len(items) == 3
    assert items[0]["tag"] == "原目标"
    assert captured["kwargs"]["disable_reasoning"] is False
