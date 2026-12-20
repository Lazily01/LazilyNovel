"""质量提升回归：短段声线段落塑形、单换行去复读、硬指标提示强化。"""
from __future__ import annotations

import pytest

from app.services.chapter_text import (
    dedup_repeated_paragraphs,
    merge_environment_opening,
    shape_paragraphs_for_style,
)
from app.services.chapter_writer import _chunk_style_guidance, _style_vector_ranges

HOT_PROFILE = (
    "【声音家族：热爽短打（唯一数值口径）】"
    "avg_sentence_len=8-14, paragraph_len_median=16-28, short_para_ratio=0.5-0.7, "
    "dialogue_ratio=0.24-0.38, simile_per_1000=0-1.0, body_reaction_per_1000=0-0.6"
)
COLD_PROFILE = (
    "【声音家族：冷峻克制（唯一数值口径）】"
    "avg_sentence_len=10-17, paragraph_len_median=35-65, short_para_ratio=0.18-0.38, "
    "dialogue_ratio=0.18-0.3, simile_per_1000=0-1.0"
)


def test_style_vector_ranges_parse_numeric_ranges():
    ranges = _style_vector_ranges(HOT_PROFILE)
    assert ranges["paragraph_len_median"] == (16.0, 28.0)
    assert ranges["dialogue_ratio"] == (0.24, 0.38)
    assert ranges["simile_per_1000"] == (0.0, 1.0)


def test_chunk_style_guidance_strengthens_voice_constraints():
    hot = _chunk_style_guidance(literary=False, style_profile=HOT_PROFILE)
    assert "段落短促" in hot
    assert "禁止用「像/好像/仿佛/如同/宛如」打比方" in hot
    assert "对话驱动" in hot
    cold = _chunk_style_guidance(literary=False, style_profile=COLD_PROFILE)
    assert "段落短促" not in cold
    assert "对话驱动" not in cold


def test_shape_paragraphs_for_style_only_applies_to_short_paragraph_voices():
    body = (
        "第一段很短。\n\n"
        "他推开门，潮湿的雨气一下扑进来，屋里没开灯。桌上放着一只旧怀表，表盖朝上。"
        "他伸手去拿，指尖刚碰到冰凉的表壳，门外忽然传来一声脚步。"
    )
    hot_fixed, hot_splits = shape_paragraphs_for_style(
        body, paragraph_median_max=28, short_para_min=0.5, min_chapter_chars=0,
    )
    assert hot_splits >= 1
    assert len(hot_fixed.split("\n\n")) > len(body.split("\n\n"))
    cold_fixed, cold_splits = shape_paragraphs_for_style(
        body, paragraph_median_max=65, short_para_min=0.18, min_chapter_chars=0,
    )
    assert cold_splits == 0 and cold_fixed == body


def test_dedup_repeated_paragraphs_handles_single_newline_output():
    p1 = "「你是海事调查员。」顾淮说，「调查员见了黑匣子，第一反应是取证。你倒好，先要钥匙。」"
    p2 = "陆哲把烟塞进嘴里，没点，咬着烟嘴嚼了一下。"
    filler = "\n".join(
        f"第{i}轮海浪拍打防波堤的铁桩，雾气顺着裂缝灌进灯塔外廊，木门吱呀摇晃不止。"
        for i in range(40)
    )
    text = "\n".join([filler, p1, p2, p1, p2, "「你是来销毁的。」顾淮往前走了一步。"])
    cleaned, removed = dedup_repeated_paragraphs(text)
    assert removed == 2
    assert cleaned.count("你是海事调查员") == 1
    assert cleaned.count("咬着烟嘴嚼了一下") == 1


def test_dedup_repeated_paragraphs_removes_repeated_sentence_blocks_in_paragraph():
    line = "“赵总今晚高兴，你替他喝三杯。”老黑站在桌角，拎着开过的五粮液。"
    repeated = line * 3
    filler = "\n".join(
        f"第{i}阵风从走廊尽头灌进来，吹得门牌轻轻晃动，值班表翻过一页。" for i in range(40)
    )
    text = filler + "\n\n" + repeated + "\n\n他闻见白酒味。"
    cleaned, removed = dedup_repeated_paragraphs(text)
    assert removed >= 2
    assert cleaned.count("赵总今晚高兴，你替他喝三杯。") == 1


@pytest.mark.asyncio
async def test_stream_chapter_body_shapes_short_voice_paragraphs(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import stream_chapter_body

    long_para = "".join(
        "他推开门，潮湿的雨气一下扑进来，屋里没开灯。桌上放着一只旧怀表，表盖朝上，"
        f"盖背刻着第{i}道划痕。他伸手去拿，指尖刚碰到冰凉的表壳，门外忽然传来一声脚步。"
        for i in range(16)
    )

    async def fake_stream(*_args, **_kwargs):
        yield long_para

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    body = await stream_chapter_body(
        object(),
        chapter_title="雨夜",
        chapter_summary="他进屋找怀表。",
        style_profile=HOT_PROFILE,
        run_quality_gate=False,
    )
    paras = [p for p in body.split("\n\n") if p.strip()]
    assert len(paras) > 3


def test_slop_repair_hints_name_exact_template_and_simile_targets():
    from app.services.chapter_quality import check_chapter_quality_items
    from app.services.chapter_quality_controller import ChapterQualitySnapshot, objective_slop_items
    from app.services.chapter_quality_pipeline import slop_repair_hints

    body = "指节泛白，他跑得像一阵风。" * 20
    metrics, items = check_chapter_quality_items(body)
    snapshot = ChapterQualitySnapshot(text=body, items=tuple(items), metrics=metrics)
    hints = slop_repair_hints(body, objective_slop_items(snapshot))
    assert any("指节泛白" in hint for hint in hints)
    assert any("明喻改成直写" in hint for hint in hints)


def test_merge_environment_opening_moves_into_person_action():
    text = "白炽灯管发出低沉的嗡鸣。\n\n诊所里冷气开得足，陈默坐在对面搓着手。\n\n他开口了。"
    merged, count = merge_environment_opening(text, hero="林晚")
    assert count == 1
    first = merged.split("\n\n")[0]
    assert "陈默" in first
    # 首段本来就是人物/对白时不动
    dialogue_text = "“我总觉得少了点什么。”他说。\n\n林晚抬起头。"
    unchanged, count2 = merge_environment_opening(dialogue_text, hero="林晚")
    assert count2 == 0 and unchanged == dialogue_text


def test_merge_environment_opening_reorders_leading_environment_sentence():
    text = (
        "诊室的冷白灯光压下来，消毒水味贴着鼻尖。陈默冲进来，外套没脱，说话时两手一直在搓。\n\n"
        "“我总觉得少了点什么。”"
    )
    merged, count = merge_environment_opening(text, hero="林晚")
    assert count == 1
    first = merged.split("\n\n")[0]
    assert first.startswith("陈默冲进来")
    assert "诊室的冷白灯光压下来" in first
    # 不改字词：只是把环境句后移（字符集合不变）
    assert sorted("".join(text.split())) == sorted("".join(merged.split()))


def test_ending_hard_rule_matches_voice_hook_requirements():
    from app.services.chapter_writer import _ending_hard_rule

    hook = _ending_hard_rule("结尾必须是留悬念的钩子对话，不总结、不抒情")
    assert "最后 240 字内必须有直接引号对白" in hook
    unfinished = _ending_hard_rule("结尾停在未完成的选择或一句没说完的话上")
    assert "未完成动作" in unfinished
    assert _ending_hard_rule("按自己的节奏收尾") == ""


def test_contract_dialogue_ratio_uses_quality_metrics_as_single_source():
    from app.services.chapter_contract import _dialogue_ratio
    from app.services.quality_metrics import analyze_text

    text = "“你来了。”他说。\n\n屋子里没有第二个人。"
    assert _dialogue_ratio(text) == analyze_text(text)["dialogue_ratio"]


@pytest.mark.asyncio
async def test_reduce_overdense_similes_rewrites_only_simile_paragraphs(monkeypatch):
    from app.services import text_model
    from app.services.chapter_quality_pipeline import reduce_overdense_similes

    body = (
        "他跑得像一阵风。\n\n"
        "她笑得很甜。\n\n"
        "天空像被水洗过。"
    )

    async def fake_complete(messages, _cfg, **_kwargs):
        assert "像/好像/仿佛" in messages[0]["content"]
        return (
            '{"paragraphs":['
            '{"i":1,"text":"他跑得很快。"},'
            '{"i":2,"text":"天空很干净。"}'
            ']}'
        )

    monkeypatch.setattr(text_model, "complete_chat", fake_complete)
    reduced, edits = await reduce_overdense_similes(object(), body)
    assert edits == 2
    assert "像" not in reduced
    assert "她笑得很甜。" in reduced


def test_mechanical_fingerprint_hints_name_exact_hits():
    from app.services.chapter_quality import QualityItem
    from app.services.chapter_quality_controller import ChapterQualitySnapshot, objective_slop_items
    from app.services.chapter_quality_pipeline import repairable_failures, slop_repair_hints

    body = (
        "那声音很轻。\n\n"
        "连他自己都不知道为什么后退。\n\n"
        "他等了七天，又等了七天。"
    )
    snapshot = ChapterQualitySnapshot(
        text=body,
        items=(
            QualityItem("even", "style", "连…都/也=1（要求 ≤1）"),
            QualityItem("that_start", "style", "那字开头句=1（要求 ≤1）"),
            QualityItem("repeated_time_unit", "style", "重复时间量词=['七天']"),
        ),
        metrics={},
    )
    slop = objective_slop_items(snapshot)
    assert {"even", "that_start", "repeated_time_unit"} <= {item.code for item in slop}
    hints = slop_repair_hints(body, slop, limit=4)
    assert any("连他自己" in hint for hint in hints)
    assert any("那声音很轻" in hint for hint in hints)
    assert any("七天" in hint for hint in hints)
    failures = repairable_failures(snapshot, limit=3)
    assert any("连他自己" in failure for failure in failures)


def test_expansion_ask_words_keeps_request_under_model_overwrite():
    from app.services.chapter_quality_pipeline import expansion_ask_words

    ask = expansion_ask_words(1835, 2200)
    assert ask == 185
    assert 1835 + ask >= 2000
    assert 1835 + ask * 2 <= 2400
    assert expansion_ask_words(2200, 2200) == 0


@pytest.mark.asyncio
async def test_expand_chapter_body_prompt_carries_range_and_anti_slop(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import expand_chapter_body

    captured = {}

    async def fake_complete(messages, _cfg, **_kwargs):
        captured["system"] = messages[0]["content"]
        captured["user"] = messages[1]["content"]
        return "补写一段推进和人物动作。" * 30

    monkeypatch.setattr(text_model, "complete_chat", fake_complete)
    result = await expand_chapter_body(
        object(),
        "开头一段。\n\n章末钩子。",
        chapter_title="测试章",
        target_words=2200,
        needed_words=450,
    )
    assert result.error == ""
    assert "全章允许 2000~2400 字" in captured["user"]
    assert "至少 370 字" in captured["user"]
    assert "不新增模板高频词" in captured["system"]
    assert result.text.endswith("\n\n章末钩子。")


@pytest.mark.asyncio
async def test_expand_chapter_body_prompt_carries_dialogue_ratio(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import expand_chapter_body

    captured = {}

    async def fake_complete(messages, _cfg, **_kwargs):
        captured["user"] = messages[1]["content"]
        return "“你来了。”他说。“嗯。”她答。" * 20

    monkeypatch.setattr(text_model, "complete_chat", fake_complete)
    await expand_chapter_body(
        object(),
        "开头一段。\n\n章末钩子。",
        chapter_title="测试章",
        target_words=2200,
        needed_words=200,
        style_profile=HOT_PROFILE,
    )
    assert "全章对话占比当前 0%" in captured["user"]
    assert "补写内容必须以带引号直接对话为主" in captured["user"]
    assert "比喻 0 处" in captured["user"]
