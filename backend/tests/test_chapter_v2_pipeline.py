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


@pytest.mark.asyncio
async def test_generate_story_branches_returns_normalized_cards():
    fake_json = json.dumps({
        "branches": [
            {
                "label": "正面对峙",
                "summary": "林晚直接拨通陌生号码追问表盘来历。",
                "twist": "对方反问她抽屉里的旧照片。",
                "ending_hook": "电话骤然挂断，门铃响起。",
                "risk": "容易过早消耗神秘感。",
                "bullets": [
                    {"tag": "原目标", "text": "查明刻字来源"},
                    {"tag": "行动转折", "text": "主动回拨试探"},
                ],
            },
            {
                "label": "暗中查档",
                "summary": "避开正面联系，先翻旧档案室。",
                "twist": "档案缺了一页。",
                "ending_hook": "发现值班表涂改。",
                "risk": "节奏偏慢。",
                "bullets": [{"tag": "原目标", "text": "核对诊所档案"}],
            },
        ]
    }, ensure_ascii=False)
    ctx = _mock_ctx()
    ctx["prev_chapter_sha256"] = "deadbeef12345678"
    with patch.object(v2, "complete_chat", new=AsyncMock(return_value=fake_json)):
        res = await v2.generate_story_branches(ctx, SimpleNamespace(model="test"))
    assert res["prev_chapter_sha256"] == "deadbeef12345678"
    assert len(res["branches"]) == 2
    assert res["branches"][0]["label"] == "正面对峙"
    assert res["branches"][0]["bullets"][0]["tag"] == "原目标"


@pytest.mark.asyncio
async def test_adjust_chapter_length_validates_verbatim_before():
    body = "夜深了，诊所前台只剩一盏台灯。\n\n林晚盯着表盖里的名字，指节微微发白。" + "。" * 60
    fake_json = json.dumps({
        "before": "林晚盯着表盖里的名字，指节微微发白。",
        "after": "林晚盯着表盖里那行细小的刻字，指节微微发白。窗外雨点拍着铁皮棚，她把怀表翻了个面，重新确认了一遍时间戳。",
        "note": "扩写了查看刻字时的细节停顿",
    }, ensure_ascii=False)
    with patch.object(v2, "complete_chat", new=AsyncMock(return_value=fake_json)):
        res = await v2.adjust_chapter_length(_mock_ctx(), body, SimpleNamespace(model="test"), direction="expand")
    assert res["direction"] == "expand"
    assert "时间戳" in res["after"]

    bad_json = json.dumps({
        "before": "一段不存在于原文的句子",
        "after": "替换后内容",
        "note": "测试",
    }, ensure_ascii=False)
    with patch.object(v2, "complete_chat", new=AsyncMock(return_value=bad_json)):
        with pytest.raises(v2.UpstreamError):
            await v2.adjust_chapter_length(_mock_ctx(), body, SimpleNamespace(model="test"), direction="expand")


def test_long_range_memory_blocks_and_foreshadow_filter():
    assert v2._extract_foreshadow_chapter_num({"planted_chapter": 3}) == 3
    assert v2._extract_foreshadow_chapter_num({"attributes": {"first_chapter": 5}}) == 5
    assert v2._extract_foreshadow_chapter_num({"summary": "无章号"}) is None

    ctx = _mock_ctx()
    ctx["memory_item_anchor"] = "- 铜怀表（第1章转交→周洁【当前在周洁处/离手】）"
    ctx["memory_pending_fs"] = "- [第1章已埋·待回收] 「停在三点十分的表」"
    ctx["memory_foreshadow_plan"] = "- 本章要埋的伏笔：「旧钥匙」"
    ctx["epistemic_guard"] = "- 主视角角色：林晚（读者已知 ≠ 角色已知）"
    prompt = v2.build_v2_draft_prompt(ctx)
    assert "道具与设施硬约束" in prompt
    assert "FS_CANDIDATE" in prompt
    assert "读者已知 ≠ 角色已知" in prompt
    assert "非已发生事实" in prompt


@pytest.mark.asyncio
async def test_load_v2_chapter_context_async_filters_future_foreshadow():
    base_ctx = _mock_ctx()
    fake_fs = [
        {"name": "旧钥匙", "summary": "第1章门缝里掉落", "planted_chapter": 1},
        {"name": "暗门密室", "summary": "第5章才埋", "planted_chapter": 5},
    ]
    with (
        patch.object(v2, "load_v2_chapter_context", return_value=base_ctx),
        patch("app.services.conversation_tools.anchors._build_bible_anchor", new=AsyncMock(return_value=("林晚", "- 本章要埋的伏笔：「照片」"))),
        patch("app.services.conversation_tools.writing._context._prewrite_item_anchor", new=AsyncMock(return_value="- 铜怀表已离手")),
        patch("app.services.conversation_tools.anchors._build_writing_anchors", new=AsyncMock(return_value=("", ""))),
        patch("app.services.memory_facts.get_story_world_state", new=AsyncMock(return_value={"foreshadowing": fake_fs})),
        patch("app.services.recall_service.recall_for_context", new=AsyncMock(return_value={"characters": [], "related_facts": []})),
    ):
        ctx = await v2.load_v2_chapter_context_async(None, 10, 2)  # type: ignore[arg-type]
    assert "旧钥匙" in ctx["memory_pending_fs"]
    assert "暗门密室" not in ctx["memory_pending_fs"]
    assert "铜怀表" in ctx["memory_item_anchor"]
    assert "照片" in ctx["memory_foreshadow_plan"]


def test_character_anchors_include_voice_cards_and_genre_tone():
    bp = {
        "characters_state": [
            {
                "name": "林晚",
                "role": "主角",
                "state": "夜班值守",
                "speech_habit": "句短直给，不爱寒暄",
                "voice_sample": "先看记录，别急着下结论。",
            }
        ]
    }
    text = v2._character_anchors(bp, {})
    assert "说话习惯：句短直给，不爱寒暄" in text
    assert "典型台词：先看记录，别急着下结论。" in text
    assert "像……" in v2._genre_voice_hint("悬疑")
    assert "吐槽" in v2._genre_voice_hint("都市爽文")

    ctx = _mock_ctx()
    ctx["genre_voice_hint"] = v2._genre_voice_hint("都市")
    ctx["freshness_memo"] = "- 前文已用过的比喻意象：「像硬币掉进深井」"
    prompt = v2.build_v2_draft_prompt(ctx)
    assert "题材表达倾向" in prompt
    assert "跨章去重备忘" in prompt


@pytest.mark.asyncio
async def test_polish_paragraph_for_slop_uses_fast_no_reasoning():
    captured: dict = {}
    body = "走廊尽头风很凉。\n\n那声响又轻又远，像落进深井里的一枚硬币。\n\n她没有回头。"

    async def fake_complete(messages, cfg, **kwargs):
        captured["kwargs"] = kwargs
        return json.dumps({
            "after": "那声响隔着两扇门传过来，闷得像压了一层棉絮。",
            "note": "替换了跨章复用的深井硬币比喻",
        }, ensure_ascii=False)

    with patch.object(v2, "complete_chat", new=AsyncMock(side_effect=fake_complete)):
        res = await v2.polish_paragraph_for_slop(
            _mock_ctx(),
            body,
            quote="像落进深井里的一枚硬币",
            reason="与上一章比喻相似",
            cfg=SimpleNamespace(model="test"),
        )
    assert captured["kwargs"]["disable_reasoning"] is True
    assert res["before"] == "那声响又轻又远，像落进深井里的一枚硬币。"
    assert "棉絮" in res["after"]


def test_transition_handoff_and_per_model_writing_notes():
    ctx = _mock_ctx()
    handoff = v2._build_transition_handoff(ctx)
    assert "上章停笔画面" in handoff
    assert "前置起点（Pre）" in handoff
    assert "必达变化（Post）" in handoff
    assert "严禁越界（Forbid）" in handoff

    cfg = SimpleNamespace(capabilities={"writing_notes": "易超字数，偏爱硬币比喻"})
    notes = v2._model_writing_notes(cfg)
    assert notes == "易超字数，偏爱硬币比喻"

    prompt = v2.build_v2_draft_prompt(ctx, writer_notes=notes)
    assert "章节交接与状态边界（Pre / Post / Forbid）" in prompt
    assert "当前写作模型专属避坑备忘" in prompt
    assert "偏爱硬币比喻" in prompt
    # 近因置底：模型专属避坑备忘应排在设计卡之后、动笔指令之前
    assert prompt.index("【本章设计卡】") < prompt.index("【当前写作模型专属避坑备忘")

    ctx_tp = _mock_ctx()
    ctx_tp["prev_text"] = "凌晨两点，他在滨海市港口的旧仓库里找到一张三天前的收据。"
    ctx_tp["premise"] = "故事发生在滨海市。"
    handoff_tp = v2._build_transition_handoff(ctx_tp)
    assert "时间承接锚点" in handoff_tp
    assert "地名一致性锚点" in handoff_tp
    assert "滨海市" in handoff_tp


@pytest.mark.asyncio
async def test_stream_single_pass_respects_disable_thinking_false():
    captured: dict = {}

    async def fake_stream(messages, cfg, **kwargs):
        captured["kwargs"] = kwargs
        yield "正文内容"

    cfg = SimpleNamespace(model="no-disable", capabilities={"disable_thinking": False})
    with patch.object(v2, "stream_with_system", side_effect=fake_stream):
        chunks = [d async for d in v2.stream_chapter_single_pass(_mock_ctx(), cfg, disable_reasoning=True)]
    assert chunks == ["正文内容"]
    assert captured["kwargs"]["disable_reasoning"] is False


def test_character_anchors_merge_profile_voices_and_fallback():
    bp = {
        "characters_state": [
            {"name": "林晚", "role": "主角", "state": "值夜班"},
        ]
    }
    raw_profiles = json.dumps({
        "version": 1,
        "characters": [
            {
                "id": "c1",
                "name": "林晚",
                "roleType": "main",
                "gender": "女",
                "tag": "冷静",
                "personality": "谨慎",
                "speechHabit": "先问细节再给结论",
                "voiceSample": "“表停在几点，你再说一遍。”",
            },
            {
                "id": "c2",
                "name": "老周",
                "roleType": "secondary",
                "gender": "男",
                "tag": "门卫",
                "personality": "爱唠叨",
                "speechHabit": "句尾带反问",
                "voiceSample": "“这年头哪有半夜修表的？”",
            },
        ],
    }, ensure_ascii=False)
    profile_chars = v2._parse_profile_characters(raw_profiles)
    anchors = v2._character_anchors(bp, {}, profile_chars)
    assert "林晚（主角，女）：值夜班" in anchors
    assert "先问细节再给结论" in anchors
    assert "老周（次要角色，男）：爱唠叨" in anchors
    assert "这年头哪有半夜修表的？" in anchors


def test_fused_context_blocks_author_settings_scene_affect_and_style_reference():
    ctx = _mock_ctx()
    ctx["memory_author_settings"] = "- 林晚：左利手，从不用右手写字"
    ctx["memory_prev_setting"] = "时间：凌晨两点 / 地点：记忆诊所前台 / 环境：雨声敲窗"
    ctx["memory_prev_setting_has_time"] = True
    ctx["memory_prev_affect"] = "- 林晚（情绪：戒备；态度：对顾沉舟=试探）"
    ctx["style_reference"] = "走廊的感应灯慢了半拍，他把钥匙捏在指缝里，没急着拧锁。"

    handoff = v2._build_transition_handoff(ctx)
    assert "上章核验场景：时间：凌晨两点 / 地点：记忆诊所前台" in handoff
    # 已有核验时间时不再追加正则时间猜测
    assert "时间承接锚点" not in handoff

    prompt = v2.build_v2_draft_prompt(ctx)
    assert "【作者固定设定（最高优先级" in prompt
    assert "左利手，从不用右手写字" in prompt
    assert "【上章核验情绪与态度" in prompt
    assert "对顾沉舟=试探" in prompt
    assert "【样章声线参考" in prompt
    assert "感应灯慢了半拍" in prompt


def test_must_plant_foreshadow_promoted_to_recency_and_urban_voice_hint():
    ctx = _mock_ctx()
    ctx["memory_foreshadow_plan"] = "- 本章要埋的伏笔：「苏晚晴随身带着一张合影，上面有个侧脸像林夜」（后续约第15章回收）"
    prompt = v2.build_v2_draft_prompt(ctx)
    assert "【本章规划必埋伏笔" in prompt
    assert prompt.index("【本章设计卡】") < prompt.index("【本章规划必埋伏笔")
    assert "合影" in prompt
    assert "后续约第15章回收" not in prompt
    assert "本章只埋不破" in prompt
    urban_hint = v2._genre_voice_hint("都市")
    assert "对话" in urban_hint
    assert "悬疑独处腔" in urban_hint


@pytest.mark.asyncio
async def test_unprobed_endpoint_auto_falls_back_from_empty_thinking():
    from app.services.text_model import EmptyModelResponse

    calls: list[dict] = []

    async def fake_complete(messages, cfg, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise EmptyModelResponse("empty")
        return '{"summary": "ok", "findings": []}'

    unprobed_cfg = SimpleNamespace(model="m-unprobed", capabilities={})
    with patch.object(v2, "complete_chat", side_effect=fake_complete):
        out = await v2._complete_with_bounded_thinking(
            [{"role": "user", "content": "hi"}],
            unprobed_cfg,
            timeout=30,
            max_tokens=2048,
            budget_tokens=512,
        )
    assert "findings" in out
    assert len(calls) == 2
    assert calls[0]["disable_reasoning"] is False
    assert calls[1]["disable_reasoning"] is True

    calls.clear()
    no_disable_cfg = SimpleNamespace(model="m-nodisable", capabilities={"disable_thinking": False})
    with patch.object(v2, "complete_chat", side_effect=fake_complete):
        out2 = await v2._complete_with_bounded_thinking(
            [{"role": "user", "content": "hi"}],
            no_disable_cfg,
            timeout=30,
            max_tokens=2048,
            budget_tokens=512,
        )
    assert "findings" in out2
    assert calls[1]["extra_body"] == {"reasoning_effort": "low"}
    assert calls[1]["max_tokens"] >= 6144


@pytest.mark.asyncio
async def test_stream_single_pass_auto_uses_low_reasoning_when_supported():
    captured: dict = {}

    async def fake_stream(messages, cfg, **kwargs):
        captured["kwargs"] = kwargs
        yield "正文"

    cfg = SimpleNamespace(model="m-effort", capabilities={"disable_thinking": True, "reasoning_effort_supported": True})
    with patch.object(v2, "stream_with_system", side_effect=fake_stream):
        chunks = [d async for d in v2.stream_chapter_single_pass(_mock_ctx(), cfg)]
    assert chunks == ["正文"]
    assert captured["kwargs"]["disable_reasoning"] is False
    assert captured["kwargs"]["extra_body"] == {"reasoning_effort": "low"}
    assert captured["kwargs"]["max_tokens"] >= 6144

