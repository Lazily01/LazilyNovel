"""写入工具错误路径：取消异常不能被包装，且不能误收尾上一章的 run。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


@pytest.mark.asyncio
async def test_write_chapter_propagates_cancel_and_clears_stale_run(monkeypatch):
    from app.services.conversation_tools.writing import _guard, tool_write

    events: list[str] = []
    deps = SimpleNamespace(
        story_id=1,
        user_id=1,
        chapter_run_id="old-chapter-run",
        cfg_for=lambda _task: object(),
        progress=None,
    )
    ctx = SimpleNamespace(deps=deps)

    monkeypatch.setattr(_guard, "_same_chapter_write_refusal", lambda *_a: "")
    monkeypatch.setattr(_guard, "_chapter_has_text", lambda *_a: False)
    monkeypatch.setattr(_guard, "_release_chapter_slot", lambda *_a: events.append("released"))

    async def cancelled(*_a, **_k):
        raise asyncio.CancelledError()

    monkeypatch.setattr(tool_write, "_load_chapter_context", cancelled)
    from app.services import chapter_run

    finished: list[tuple] = []
    monkeypatch.setattr(chapter_run, "finish_run", lambda *a, **k: finished.append((a, k)))

    with pytest.raises(asyncio.CancelledError):
        await tool_write.write_chapter(ctx, 2)

    assert deps.chapter_run_id is None
    assert "released" in events
    # 上一章遗留的 run 不能被误标成 failed
    assert finished == []
