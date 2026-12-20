"""追加正文应在同一行锁内读取旧稿并写回，避免并发保存丢字。"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.conversation_tools.writing import tool_append
from app.services.conversation_tools.deps import _ConvDeps


@pytest.mark.asyncio
async def test_append_locks_chapter_before_read_modify_write(monkeypatch):
    chapter = SimpleNamespace(novel_content="<p>旧稿</p>", content_source="manual")
    query = MagicMock()
    query.filter.return_value = query
    query.with_for_update.return_value = query
    query.first.return_value = chapter
    db = MagicMock()
    db.__enter__.return_value = db
    db.query.return_value = query
    monkeypatch.setattr(tool_append, "SessionLocal", lambda: db)
    monkeypatch.setattr(tool_append, "fence_turn_write", lambda *_args: None)
    monkeypatch.setattr(tool_append, "snapshot_chapter_revision", lambda *_args, **_kwargs: None)

    async def finish(_ctx, result):
        return result

    monkeypatch.setattr(tool_append, "_finish_write", finish)
    ctx = SimpleNamespace(deps=_ConvDeps(story_id=9, turn_id=None, auto_sync=False))

    result = await tool_append.append_to_chapter(ctx, 4, "续写")

    query.with_for_update.assert_called_once_with()
    assert chapter.novel_content == "<p>旧稿</p><p>续写</p>"
    assert "已追加到第4章" in result
