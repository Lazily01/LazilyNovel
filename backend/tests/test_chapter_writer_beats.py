from app.services.chapter_writer import _render_beats
import pytest


def test_render_beats_keeps_complete_fact_instead_of_cutting_mid_sentence():
    fact = "次日凌晨再进入候车厅，墙上的钟始终停在三点十七分；即使广播报时，指针也不移动。"
    beats = _render_beats({"timeline": fact, "items": [{"name": "挂钟", "state": fact}]})

    assert f"时间：{fact}" in beats
    assert f"道具·挂钟，状态：{fact}" in beats


def test_render_beats_includes_dialogue_plan():
    beats = _render_beats({
        "dialogue_plan": [{
            "scene": "安检口",
            "who": "周起 / 老张",
            "conflict": "第十一站是不是故障",
            "turn": "老张回避，周起更确定",
        }],
    })
    assert "对话场景·安检口，周起 / 老张，第十一站是不是故障，老张回避，周起更确定" in beats


def test_word_budget_is_split_into_executable_stages():
    from app.services.chapter_writer import _word_budget_block

    block = _word_budget_block(2000)
    assert "开场与承接约 300 字" in block
    assert "推进与冲突约 800 字" in block
    assert "转折与代价约 500 字" in block
    assert "收束与钩子约 400 字" in block


def test_small_chapter_budget_does_not_exceed_total():
    from app.services.chapter_writer import _word_budget_block

    block = _word_budget_block(500)
    assert "开场与承接约 75 字" in block
    assert "推进与冲突约 200 字" in block
    assert "转折与代价约 125 字" in block
    assert "收束与钩子约 100 字" in block


@pytest.mark.asyncio
async def test_staged_draft_measures_real_text_before_assigning_remaining_budget(monkeypatch):
    import copy
    from app.services import text_model
    from app.services.chapter_writer import stream_chapter_body

    requests, streamed = [], []
    parts = ["甲" * 900, "乙" * 700, "丙" * 398]

    async def stream(messages, _cfg, **kwargs):
        index = len(requests)
        requests.append((copy.deepcopy(messages), kwargs))
        yield parts[index]

    monkeypatch.setattr(text_model, "stream_with_system", stream)
    body = await stream_chapter_body(
        object(), chapter_title="修复", chapter_summary="取回物证后面对追问。",
        target_words=2000, style_layer="短句，第一人称，每段可以只有一句。",
        run_quality_gate=False, on_chunk=streamed.append,
    )
    assert body == "\n\n".join(parts)
    assert "".join(streamed) == body
    assert len(requests) == 3
    assert "程序已计数 900 字" in requests[1][0][-1]["content"]
    assert "本次只新增约 408 字" in requests[1][0][-1]["content"]
    assert "程序已计数 1600 字" in requests[2][0][-1]["content"]
    assert "本次只新增约 269 字" in requests[2][0][-1]["content"]
    assert "完成节拍卡中尚未完成的本章落点" in requests[2][0][-1]["content"]
    assert parts[0] in [m["content"] for m in requests[2][0]]
    for messages, kwargs in requests:
        assert "短句，第一人称，每段可以只有一句。" in messages[0]["content"]
        assert "借入下一拍" not in messages[0]["content"]
        # 文风模板优先决定节奏/配比，但去AI底线与叙事架构不能被丢掉。
        assert "每段 3-6 句" not in kwargs["system_prompt"]
        assert "去AI味底线" in kwargs["system_prompt"]
        assert "禁AI模板套语" in kwargs["system_prompt"]
        assert "叙事架构" in kwargs["system_prompt"]


@pytest.mark.asyncio
async def test_empty_later_segment_never_returns_half_a_chapter(monkeypatch):
    from app.exceptions import UpstreamError
    from app.services import text_model
    from app.services.chapter_writer import stream_chapter_body

    count = 0

    async def stream(*_args, **_kwargs):
        nonlocal count
        count += 1
        yield "正文。" * 100 if count == 1 else ""

    monkeypatch.setattr(text_model, "stream_with_system", stream)
    with pytest.raises(UpstreamError, match="不完整初稿"):
        await stream_chapter_body(object(), chapter_title="物证", chapter_summary="核对物证。",
                                  target_words=2000, run_quality_gate=False)


@pytest.mark.asyncio
async def test_switching_style_invalidates_the_beats_cache(monkeypatch):
    from types import SimpleNamespace
    from app.services.conversation_tools.deps import _ConvDeps
    from app.services.conversation_tools.writing._beats import _get_or_generate_beats

    seen = []

    async def generate(_cfg, **kwargs):
        seen.append(kwargs["style_requirements"])
        return "- 时间：当天。\n- 写作推进1：按当前文风开场。"

    monkeypatch.setattr("app.services.chapter_writer.generate_chapter_beats", generate)
    info = dict(title="物证", summary="核验物证", style_note="", prev_ending="", genre="悬疑",
                audience="", anchors="", style_layer="前三句冲突。")
    ctx = SimpleNamespace(deps=_ConvDeps(story_id=987654))
    await _get_or_generate_beats(ctx, object(), chapter_number=1, info=info, guidance="")
    await _get_or_generate_beats(ctx, object(), chapter_number=1, info=info, guidance="")
    info["style_layer"] = "舒缓叙述。"
    await _get_or_generate_beats(ctx, object(), chapter_number=1, info=info, guidance="")
    assert seen == ["前三句冲突。", "舒缓叙述。"]


@pytest.mark.asyncio
async def test_author_original_and_prior_source_reach_both_independent_writers(monkeypatch):
    import json
    from app.services import text_model
    from app.services.chapter_writer import generate_chapter_beats, stream_chapter_body

    requests = []
    prior = "清晨六点四十，沈宁离开医院。" + "沿街走了一段路。" * 240 + "她带着收据往回走。"
    author = "承接清晨返院，收据姓名尚不能认证来客身份。只写第四章。"

    async def capture(messages, _cfg, **_kwargs):
        requests.append(messages[0]["content"])
        if len(requests) == 1:
            yield json.dumps({"timeline": "清晨返院核验收据"}, ensure_ascii=False)
        else:
            yield "沈宁走回医院。" * 40

    monkeypatch.setattr(text_model, "stream_with_system", capture)
    args = dict(chapter_title="返院", chapter_summary="核验收据", prev_ending=prior[-1500:],
                prev_source_excerpt=prior, author_request=author, guidance="多写对话")
    await generate_chapter_beats(object(), **args)
    await stream_chapter_body(object(), **args, run_quality_gate=False)
    for prompt in requests:
        assert prior in prompt
        assert author in prompt
        assert "作者原始请求" in prompt
        assert "多写对话" in prompt


@pytest.mark.asyncio
async def test_incremental_revision_prompt_keeps_original_request_and_source(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import revise_with_feedback
    prompts = []

    async def complete(messages, _cfg, **_kwargs):
        prompts.append(messages[1]["content"])
        return "沈宁重新核对录像里的时间戳。" * 40

    monkeypatch.setattr(text_model, "complete_chat", complete)
    await revise_with_feedback(object(), "她追查来客。" * 50, "修改来源", chapter_title="返院",
        author_request="只改两处来源问题，其他情节保留。",
        continuity_context="前章：她只在屏幕里看到了来客，没有到访现场。",
        style_layer="短句推进；每段只承载一个动作。")
    assert "只改两处来源问题，其他情节保留。" in prompts[0]
    assert "没有到访现场" in prompts[0]
    assert "【文风模板（作者最后一次选择，唯一文风依据" in prompts[0]
    assert "短句推进；每段只承载一个动作。" in prompts[0]


@pytest.mark.asyncio
async def test_writer_system_word_range_matches_story_target(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import stream_chapter_body

    prompts: list[str] = []

    async def fake_stream(*_args, system_prompt: str, **_kwargs):
        prompts.append(system_prompt)
        yield "陈凡推开丹房门。" * 30

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    await stream_chapter_body(
        object(), chapter_title="逆炼之秘", chapter_summary="丹房出事",
        target_words=1200, run_quality_gate=False,
    )
    assert "只写本次请求的正文（330-470字）" in prompts[0]
    assert "1000-1400字" not in prompts[0]
    assert "1500-3000字" not in prompts[0]


@pytest.mark.asyncio
async def test_severe_overlength_uses_full_compression_revision_mode(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import revise_chapter_body

    requests = []

    async def complete(messages, _cfg, **_kwargs):
        requests.append(messages)
        return "甲" * 2000

    monkeypatch.setattr(text_model, "complete_chat", complete)
    await revise_chapter_body(
        object(), "甲" * 3200, ["字数=3200，要求 1800~2200"],
        chapter_title="超长篇", target_words=2000,
    )

    assert "整章压缩重写" in requests[0][0]["content"]
    assert "严重超长稿" in requests[0][1]["content"]


@pytest.mark.asyncio
async def test_prior_condition_snapshot_policy_reaches_beats_and_body_requests(monkeypatch):
    import json
    from types import SimpleNamespace

    from app.core import database
    from app.services import blueprint_service, memory_facts, story_service, text_model
    from app.services.chapter_writer import stream_chapter_body
    from app.services.conversation_tools.anchors import _build_writing_anchors
    from app.services.conversation_tools.deps import _ConvDeps
    from app.services.conversation_tools.writing._beats import _get_or_generate_beats
    from app.services.conversation_tools.writing._context import _fit_budget_weighted, dynamic_anchor_budget

    prior = "清晨，宁岚穿着睡袍，紧张地拽着衣角。薛安仍被羁押在看守所。"
    next_scene = "次日下午，宁岚穿好外套去探望薛安，门卫要求她先登记。"
    fixed_rule = "挂钟永远停在三点十七分。"
    reads, requests = [], []

    class ReadOnlySession:
        def __enter__(self): return self
        def __exit__(self, *_args): return None

    monkeypatch.setattr(database, "SessionLocal", ReadOnlySession)
    monkeypatch.setattr(blueprint_service, "get_story_blueprint", lambda *_args: {"version": 1})
    monkeypatch.setattr(story_service, "get_story_bible", lambda *_args: {"author_prompt": fixed_rule})

    async def conditions(_story_id, _names=None, chapter_end=None, *, verified_only=False):
        assert verified_only
        reads.append(chapter_end)
        return [
            {"name": "宁岚", "chapter": 7, "condition": "穿着睡袍，紧张地拽着衣角"},
            {"name": "薛安", "chapter": 7, "condition": "被羁押在看守所"},
        ]

    async def participants(*_args, **_kwargs): return {"宁岚", "薛安"}
    async def empty_world(*_args, **_kwargs): return {}
    monkeypatch.setattr(memory_facts, "get_character_conditions", conditions)
    monkeypatch.setattr(memory_facts, "get_chapter_participants", participants)
    monkeypatch.setattr(memory_facts, "get_story_world_state", empty_world)

    async def capture(messages, _cfg, *, system_prompt, **_kwargs):
        requests.append({"messages": messages, "system": system_prompt})
        if len(requests) == 1:
            yield json.dumps({
                "timeline": "次日下午，经明确时间过渡去探视，羁押状态仍在。",
                "emotion": {"start": "担心", "end": "稍安心"},
                "characters": [{"name": "宁岚", "knows": "薛安仍被羁押"}],
            }, ensure_ascii=False)
        else:
            yield next_scene * 12

    monkeypatch.setattr(text_model, "stream_with_system", capture)
    _core, main = await _build_writing_anchors(991, next_scene, prior, "宁岚", 8)
    anchors = _fit_budget_weighted([(main, 1.0)], dynamic_anchor_budget(8))
    info = {
        "title": "探视", "summary": next_scene, "prev_ending": prior,
        "style_note": "", "genre": "", "audience": "", "anchors": anchors,
    }
    ctx = SimpleNamespace(deps=_ConvDeps(story_id=991))
    beats = await _get_or_generate_beats(ctx, object(), chapter_number=8, info=info, guidance="")
    body = await stream_chapter_body(
        object(), chapter_title="探视", chapter_summary=next_scene,
        prev_ending=prior, anchors=anchors, beats=beats, run_quality_gate=False,
    )

    assert reads == [7]
    assert len(requests) == 2
    assert body == next_scene * 12
    for request in requests:
        prompt = request["messages"][0]["content"]
        assert prior in prompt
        assert "宁岚（截至第7章）：穿着睡袍，紧张地拽着衣角" in prompt
        assert "薛安（截至第7章）：被羁押在看守所" in prompt
        assert fixed_rule in prompt
        assert "写作起点" in prompt
        assert "无需全章逐项维持或复述" in prompt
        assert "死亡、羁押、重伤" in request["system"]
        assert "作者明确的永久规则仍优先" in request["system"]


@pytest.mark.asyncio
async def test_chunk_style_guidance_respects_classical_and_custom_styles(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import stream_chapter_body

    captured_chunks: list[str] = []

    async def fake_stream(messages, _cfg, **_kwargs):
        captured_chunks.append(messages[-1]["content"])
        yield "风过回廊，铜铃微响。" * 45

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    await stream_chapter_body(
        object(),
        chapter_title="夜雨入阁",
        chapter_summary="沈令仪独自穿过回廊听见低语。",
        target_words=2000,
        style_note="女频古言·典雅",
        style_profile="【声音家族：古典雅致】dialogue_ratio=0.2-0.35, simile_per_1000=1-3\n【可核对参数】register=classical",
        run_quality_gate=False,
    )
    assert len(captured_chunks) == 3
    for prompt in captured_chunks:
        assert "不少于 3 轮" not in prompt
        assert "不用「像/仿佛/如同」比喻句" not in prompt
        assert "严格贴合前文指定的文风参数" in prompt

    captured_chunks.clear()
    await stream_chapter_body(
        object(),
        chapter_title="当面算账",
        chapter_summary="林川当场反击。",
        target_words=2000,
        style_note="番茄快节奏",
        style_profile="【声音家族：热爽短打】dialogue_ratio=0.35-0.5, simile_per_1000=0-1",
        run_quality_gate=False,
    )
    assert len(captured_chunks) == 3
    # 2026-12-14：分段提示不再按题材硬编码描写主体/对话配额，只提醒遵守已选文风
    assert "严格贴合前文指定的文风参数" in captured_chunks[0]
    for legacy in ("本段必须以定场氛围", "62%-78%", "先立光线冷暖", "天地气机"):
        assert legacy not in captured_chunks[0], legacy
