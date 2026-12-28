"""可选整章流程的真实入口、历史证据和隔离边界。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routers.stories import chapter_v2 as api
from app.services import chapter_v2_pipeline as pipeline
from app.services.conversation_tools.writing import tool_write


@pytest.fixture()
def ctx(monkeypatch):
    monkeypatch.setenv("LAZILY_PROSE_ENGINE", "scene")
    return {
        "story_id": 11,
        "chapter_number": 3,
        "length_type": "long",
        "perspective": "third",
        "title": "当面交差",
        "target_words": 1800,
        "summary": "程雨去见庄掌柜。",
        "premise": "她要找回失落的曲谱。",
        "card": {"must_avoid": ["暗号是秋水"], "key_events": ["解释失约的原因"]},
        "card_text": "暗号是秋水",
        "characters_text": "程雨是乐师。",
        "canon_names": ["程雨", "庄掌柜"],
        "world_rules": "旧琴不能修复。",
        "style_note": "贴近叙事人物",
        "prev_text": "她已经签下这张借据。",
        "prev_node_summary": "未经证实的旧计划",
        "earlier_chapters": [(1, "程雨从未进过城。"), (4, "未来事件不能引用。")],
        "upcoming_preview": "下章春雨里交货",
        "epistemic_guard": "本章禁泄/避让：暗号是秋水",
        "foreshadow_seeds": "本章要埋的伏笔：玉佩裂纹",
        "memory_foreshadow_plan": "玉佩裂纹（后续真相）",
        "planning_notes": ["仅给规划的动机"],
        "memory_author_settings": "程雨没学过骑马。",
    }


def test_materials_separate_sources_and_opening(ctx):
    ctx["freshness_memo"] = "- 前文高频：指节发白(3次)"
    ctx["genre_voice_hint"] = "都市题材保持口语节奏"
    snap = pipeline._scene_materials(ctx, "改成黄昏")
    plan_system, outline = snap.plan_request()
    instructions, body = snap.draft_request("行动", 1800, "")
    assert "下一章" in instructions and "第1章摘录" in body
    assert "少造装饰性比喻" in instructions and "时点约束" in plan_system
    assert "仅给规划的动机" in outline and "仅给规划的动机" not in body
    assert "贴近叙事人物" in body and "贴近叙事人物" not in outline
    assert "指节发白(3次)" in body and "都市题材保持口语节奏" in body
    assert "1530~2070" in body
    assert "章节交接与时间/地名/道具锚点" in body and "她已经签下这张借据" in body
    for text in (outline, body):
        for required in ("改成黄昏", "玉佩裂纹", "签下这张借据", "没学过骑马", "解释失约的原因"):
            assert required in text
        for forbidden in ("秋水", "春雨里交货", "后续真相", "未经证实的旧计划", "未来事件"):
            assert forbidden not in text
    opening = pipeline._scene_materials({**ctx, "chapter_number": 1}, "")
    assert "第一章" in opening.draft_request("", 1800, "")[0]
    assert "签下这张借据" not in opening.shared
    assert "第1章摘录" not in opening.shared
    assert "章节交接与时间/地名/道具锚点" not in opening.shared


def test_normalize_short_outline_trims_at_sentence_boundary():
    long_text = "她把请假条折好放进口袋。" + "许岚盯着窗外计算公交通勤时间，车流慢得让人发急。" * 7
    items = pipeline.normalize_short_outline([{"tag": "行动转折", "text": long_text}])
    assert len(items) == 1
    assert len(items[0]["text"]) <= 320
    assert items[0]["text"].endswith("。")


async def fake_body(*args, **kwargs):
    yield "程雨把纸放在桌上。" * 30


@pytest.mark.asyncio
async def test_direct_stream_routes_to_planner_and_writer_once(ctx):
    writer = SimpleNamespace(model="writer", capabilities={"reasoning_effort_supported": True})
    planner = SimpleNamespace(model="planner")
    planned = []
    calls = []

    async def plan(messages, cfg, **kwargs):
        assert cfg is planner
        planned.append(messages[1]["content"])
        ctx["summary"] = "生成途中出现的新计划"
        return json.dumps(
            {
                "items": [
                    {"tag": "前文完成", "text": "她已经签下这张借据。"},
                    {"tag": "前文完成", "text": "她又签了两份。"},
                    {"tag": "行动转折", "text": "她拿出当票"},
                ]
            },
            ensure_ascii=False,
        )

    async def stream(messages, cfg, **kwargs):
        assert cfg is writer and kwargs["extra_body"] == {"reasoning_effort": "low"}
        calls.append(messages[0]["content"])
        yield "开头"
        yield "写完。"

    def task_config(*args, task):
        return planner if task == api.TASK_BEATS else writer

    with (
        patch.object(api, "get_text_config_for_task", side_effect=task_config),
        patch.object(api, "load_v2_chapter_context_async", new=AsyncMock(return_value=ctx)),
        patch.object(pipeline, "_complete_with_bounded_thinking", side_effect=plan),
        patch.object(pipeline, "stream_with_system", side_effect=stream),
    ):
        response = await api.stream_v2_draft_endpoint(3, api.V2DraftIn(), SimpleNamespace(id=11), None, None)
        events = [e async for e in response.body_iterator]
    assert [e["event"] for e in events] == ["meta", "delta", "delta", "done"]
    assert json.loads(events[-1]["data"])["text"] == "开头写完。"
    assert len(planned) == len(calls) == 1
    assert "程雨去见庄掌柜" in planned[0] and "程雨去见庄掌柜" in calls[0]
    assert "生成途中" not in calls[0] and "又签了两份" not in calls[0]
    assert "她拿出当票" in calls[0]


@pytest.mark.asyncio
async def test_manual_scene_and_tool_commit_keep_author_edits_and_versions(ctx):
    info = dict(
        story=SimpleNamespace(length_type="long"),
        content_version=5,
        prev_content_version=4,
        target_words=1800,
        title="当面交差",
    )
    deps = SimpleNamespace(
        story_id=11,
        user_id=1,
        auto_sync=False,
        progress=None,
        chapter_run_id=None,
        cfg_for=lambda task: SimpleNamespace(model=task),
    )
    seen = []

    async def stream(messages, cfg, **kwargs):
        seen.append(messages[0]["content"])
        yield "她决定不去。" * 60

    saved = {"items": [{"tag": "行动转折", "text": "把当票交给邻居"}], "guidance": "写得安静些"}
    with (
        patch("app.services.conversation_tools.writing._guard._same_chapter_write_refusal", return_value=""),
        patch.object(tool_write, "_load_chapter_context", new=AsyncMock(return_value=info)),
        patch.object(pipeline, "load_v2_chapter_context_async", new=AsyncMock(return_value=ctx)),
        patch("app.services.chapter_v2_state.get_short_outline_state", return_value=saved),
        patch.object(pipeline, "_complete_with_bounded_thinking", new=AsyncMock()) as plan,
        patch.object(pipeline, "auto_review_and_repair_v2", new=AsyncMock(side_effect=lambda _c, body, **_kw: (body, None, 0))),
        patch.object(pipeline, "stream_with_system", side_effect=stream),
        patch("app.services.conversation_tools.writing._commit._commit_chapter_html") as commit,
        patch("app.services.conversation_tools.writing._commit._after_write_sync"),
        patch("app.services.memory_facts.sync_receipt_message", return_value="同步"),
    ):
        await tool_write.write_chapter(SimpleNamespace(deps=deps), 3)
    plan.assert_not_awaited()
    assert "把当票交给邻居" in seen[0] and "写得安静些" in seen[0]
    commit.assert_called_once()
    assert commit.call_args.kwargs["expected_content_version"] == 5
    assert commit.call_args.kwargs["expected_previous_content_version"] == 4


@pytest.mark.asyncio
async def test_invalid_plan_never_starts_writer(ctx):
    with (
        patch.object(pipeline, "_complete_with_bounded_thinking", new=AsyncMock(return_value='{"items":[]}')),
        patch.object(pipeline, "stream_with_system") as writer,
        pytest.raises(pipeline.UpstreamError),
    ):
        async for _ in pipeline.stream_chapter_single_pass(ctx, SimpleNamespace()):
            pass
    writer.assert_not_called()


@pytest.mark.parametrize(("mode", "length"), [("", "short"), ("v2", "medium"), ("scene", "script")])
@pytest.mark.asyncio
async def test_existing_routes_do_not_acquire_extra_calls(ctx, monkeypatch, mode, length):
    monkeypatch.setenv("LAZILY_PROSE_ENGINE", mode)
    ctx["length_type"] = length
    with (
        patch.object(pipeline, "_complete_with_bounded_thinking", new=AsyncMock()) as plan,
        patch.object(pipeline, "stream_with_system", side_effect=fake_body) as writer,
    ):
        assert [p async for p in pipeline.stream_chapter_single_pass(ctx, SimpleNamespace())]
    plan.assert_not_awaited()
    assert writer.call_args.kwargs["system_prompt"] == pipeline._SLIM_WRITER_SYSTEM
