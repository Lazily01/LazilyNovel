from app.services.chapter_writer import _render_beats
import pytest


def test_render_beats_keeps_complete_fact_instead_of_cutting_mid_sentence():
    fact = "次日凌晨再进入候车厅，墙上的钟始终停在三点十七分；即使广播报时，指针也不移动。"
    beats = _render_beats({"timeline": fact, "items": [{"name": "挂钟", "state": fact}]})

    assert f"时间：{fact}" in beats
    assert f"道具·挂钟，状态：{fact}" in beats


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
        continuity_context="前章：她只在屏幕里看到了来客，没有到访现场。")
    assert "只改两处来源问题，其他情节保留。" in prompts[0]
    assert "没有到访现场" in prompts[0]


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
    assert "只写这一章正文（1000-1400字）" in prompts[0]
    assert "1500-3000字" not in prompts[0]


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
