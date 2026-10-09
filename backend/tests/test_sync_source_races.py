"""Old autosync/clear callbacks cannot erase or stamp a newer manuscript."""
from types import SimpleNamespace

import pytest

from app.services import memory_facts


@pytest.mark.asyncio
@pytest.mark.parametrize("old_html", ["<p>旧正文。</p>", ""])
async def test_old_cleanup_is_given_source_guard_and_does_not_stamp_new_body(monkeypatch, old_html):
    from src.db import chapter_store
    from src.services import embedding_service

    current_html = "<p>最新正文已经抽取。</p>"
    monkeypatch.setattr(memory_facts, "_read_chapter_sync_state",
        lambda *_args: (old_html, "older-digest", "previous-task"))

    async def retained(*_args):
        return SimpleNamespace(source_digest=memory_facts._chapter_facts_hash(current_html))

    async def no_coverage(*_args):
        return False

    async def clear(_novel, _numbers, *, expected_content):
        # Models the transaction's locked live-source check, not a blind DELETE.
        from src.db.main_app_bridge import html_to_plain
        assert expected_content == html_to_plain(old_html)
        assert expected_content != html_to_plain(current_html)
        raise ValueError("正文在旧记忆清理前已经变化，未清理当前事实")

    async def no_vectors(*_args, **_kwargs):
        raise AssertionError("源锁拒绝清理后不能继续删除新向量")

    writes = []
    monkeypatch.setattr(memory_facts, "get_chapter_memory_fact", retained)
    monkeypatch.setattr(memory_facts, "_extraction_covers_chapter", no_coverage)
    monkeypatch.setattr(chapter_store, "delete_chapter_facts", clear)
    monkeypatch.setattr(embedding_service, "delete_chapter_vectors", no_vectors)
    monkeypatch.setattr(memory_facts, "_write_chapter_sync_state", lambda *_args, **kwargs: writes.append(kwargs))
    assert (await memory_facts.sync_chapter_facts(1, 1))[0] == "failed"
    assert writes == []


@pytest.mark.asyncio
async def test_old_async_start_cannot_stamp_new_chapter_ledger(monkeypatch):
    from app.core.database import Base, SessionLocal, engine
    from shared.models.chapter import Chapter
    from shared.models.story import Story

    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        story = Story(title="QA旧账本源锁")
        db.add(story)
        db.flush()
        sid = story.id
        row = Chapter(story_id=sid, chapter_number=1, title="新正文", novel_content="<p>最新正文。</p>",
                      facts_content_hash="new-digest", facts_task_id="new-task")
        db.add(row)
        db.commit()
        cid = row.id
        before_ledger = (row.facts_content_hash, row.facts_task_id)
    memory_facts._write_chapter_sync_state(sid, 1, content_hash="old-digest", task_id="old-task",
                                          expected_content="<p>旧正文。</p>")
    with SessionLocal() as db:
        row = db.get(Chapter, cid)
        assert (row.facts_content_hash, row.facts_task_id) == before_ledger
        db.delete(row)
        db.delete(db.get(Story, sid))
        db.commit()
