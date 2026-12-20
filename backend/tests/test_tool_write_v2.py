"""LAZILY_PROSE_ENGINE=v2 可选路由测试（确保兼容原有落盘契约与短细纲复用）。"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.conversation_tools.writing import tool_write


@pytest.mark.asyncio
async def test_write_chapter_routes_to_v2_when_env_enabled(monkeypatch):
    monkeypatch.setenv("LAZILY_PROSE_ENGINE", "v2")
    info = {
        "story": SimpleNamespace(length_type="long"),
        "title": "碎表",
        "content_version": 0,
        "prev_content_version": 0,
        "target_words": 2000,
    }
    deps = SimpleNamespace(
        story_id=7,
        user_id=1,
        auto_sync=False,
        progress=None,
        chapter_run_id=None,
        turn_retained_drafts={},
        turn_draft_reasons={},
        cfg_for=lambda _task: SimpleNamespace(model="test"),
    )
    ctx = SimpleNamespace(deps=deps)
    committed: dict = {}

    async def fake_stream(*args, **kwargs):
        yield "林晚推开门。" * 60

    def fake_commit(_ctx, ch_num, html, **kwargs):
        committed["ch"] = ch_num
        committed["html"] = html
        committed["expected"] = kwargs["expected_content_version"]

    with (
        patch("app.services.conversation_tools.writing._guard._same_chapter_write_refusal", return_value=""),
        patch.object(tool_write, "_load_chapter_context", new=AsyncMock(return_value=info)),
        patch("app.services.chapter_v2_pipeline.load_v2_chapter_context_async", new=AsyncMock(return_value={"title": "碎表", "target_words": 2000, "canon_names": []})),
        patch("app.services.chapter_v2_state.get_short_outline_state", return_value={"items": [{"id": "1", "tag": "原目标", "text": "验表"}], "guidance": "克制"}),
        patch("app.services.chapter_v2_pipeline.stream_chapter_single_pass", side_effect=fake_stream),
        patch("app.services.conversation_tools.writing._commit._commit_chapter_html", side_effect=fake_commit),
        patch("app.services.conversation_tools.writing._commit._after_write_sync"),
        patch("app.services.memory_facts.sync_receipt_message", return_value="已同步。"),
    ):
        receipt = await tool_write.write_chapter(ctx, 2, guidance="")

    assert committed["ch"] == 2
    assert committed["expected"] == 0
    assert "林晚推开门。" in committed["html"]
    assert "已写完第2章《碎表》" in receipt
