"""Author commits invalidate memory immediately; rollbacks and late readers do not."""
import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


def test_memory_invalidation_waits_for_commit_and_tracks_all_orm_writes(tmp_path, monkeypatch):
    import app.models  # noqa: F401
    from app.services import memory_facts
    from shared.database import Base
    from shared.models.chapter import Chapter, FACTS_SYNC_PENDING_HASH
    from shared.models.story import Story

    engine = create_engine(f"sqlite:///{tmp_path / 'committed-memory.db'}")
    Base.metadata.create_all(engine)
    calls = []
    monkeypatch.setattr(memory_facts, "_invalidate_story_memory_cache", calls.append)
    with Session(engine) as db:
        db.add(Story(id=92001, title="事务边界"))
        db.add(Chapter(story_id=92001, chapter_number=1, novel_content="<p>原稿。</p>",
            facts_content_hash=memory_facts._chapter_facts_hash("<p>原稿。</p>"), facts_task_id="completed-task"))
        db.commit()
    calls.clear()

    with Session(engine) as db:
        chapter = db.query(Chapter).one()
        chapter.novel_content = "<p>尚未提交的正文。</p>"
        db.flush()
        assert chapter.facts_content_hash == FACTS_SYNC_PENDING_HASH
        assert calls == []
        db.rollback()
        assert calls == []
        chapter = db.query(Chapter).one()
        assert chapter.novel_content == "<p>原稿。</p>"
        chapter.title = "只改标题"
        db.commit()
        assert calls == []
        chapter.novel_content = "<p>已经提交的正文。</p>"
        db.commit()
        assert calls == [92001]
        assert chapter.facts_content_hash == FACTS_SYNC_PENDING_HASH

    # 未跟踪的导入不被事件钩子自行开启付费抽取，缓存仍失效。
    calls.clear()
    with Session(engine) as db:
        chapter = Chapter(story_id=92001, chapter_number=2, novel_content="<p>导入旧稿。</p>", content_source="import")
        db.add(chapter)
        db.commit()
        chapter.novel_content = "<p>重新排版的导入正文。</p>"
        db.commit()
        assert chapter.facts_content_hash is None
        assert chapter.facts_task_id is None
        assert calls == [92001, 92001]
    engine.dispose()


def test_savepoint_commit_does_not_invalidate_before_outer_commit(tmp_path, monkeypatch):
    import app.models  # noqa: F401
    from app.services import memory_facts
    from shared.database import Base
    from shared.models.chapter import Chapter
    from shared.models.story import Story

    engine = create_engine(f"sqlite:///{tmp_path / 'savepoint-memory.db'}")
    Base.metadata.create_all(engine)
    calls = []
    monkeypatch.setattr(memory_facts, "_invalidate_story_memory_cache", calls.append)
    with Session(engine) as db:
        db.add(Story(id=92002, title="保存点边界"))
        db.add(Chapter(story_id=92002, chapter_number=1, novel_content="原稿"))
        db.commit()
        calls.clear()
        with db.begin_nested():
            db.query(Chapter).one().novel_content = "保存点里的正文"
        assert calls == []
        db.commit()
        assert calls == [92002]
    engine.dispose()


@pytest.mark.asyncio
async def test_late_profile_reader_cannot_repopulate_invalidated_cache(monkeypatch):
    from src.models.chapter_fact import ChapterFact, CharacterFact
    from src.services.entity_aggregator import cache, person
    from src.services import profile_quality_checker
    from src.db import world_structure_store

    novel_id = "cache-race-test"
    entered = asyncio.Event()
    release = asyncio.Event()
    read_count = 0

    async def load(*args, **kwargs):
        nonlocal read_count
        read_count += 1
        if read_count == 1:
            entered.set()
            await release.wait()
            appearance = "旧稿受伤"
        else:
            appearance = "新版已经康复"
        return [ChapterFact(chapter_id=1, novel_id=novel_id, characters=[CharacterFact(name="阿青", appearance=appearance)])]

    async def no_aliases(*args, **kwargs):
        return {}

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(person, "_load_chapter_facts", load)
    monkeypatch.setattr(person, "build_alias_map", no_aliases)
    monkeypatch.setattr(person, "_apply_edit_markers", nothing)
    monkeypatch.setattr(world_structure_store, "load", nothing)
    monkeypatch.setattr(profile_quality_checker, "check_person_profile", lambda *args, **kwargs: [])
    cache.invalidate_cache(novel_id)

    task = asyncio.create_task(person.aggregate_person(novel_id, "阿青"))
    await entered.wait()
    cache.invalidate_cache(novel_id)
    release.set()
    old = await task
    assert old.appearances[0].description == "旧稿受伤"
    assert cache._cache_get((novel_id, "person", "阿青", None)) is None
    current = await person.aggregate_person(novel_id, "阿青")
    assert current.appearances[0].description == "新版已经康复"
    assert read_count == 2
    cache.invalidate_cache(novel_id)

@pytest.mark.asyncio
async def test_author_correction_clears_tool_cache_after_override_commit(monkeypatch):
    from app.services import memory_facts
    from app.services.conversation_tools import cache as tool_cache
    from src.db import entity_override_store

    story_id = 92003
    key = f"{story_id}:character:阿青:3"
    tool_cache._cache_set(key, "尚未修正的旧状态")
    committed = []

    async def save_override(**kwargs):
        assert tool_cache._cache_get(key) == "尚未修正的旧状态"
        committed.append(kwargs)

    monkeypatch.setattr(entity_override_store, "save_override", save_override)
    assert await memory_facts.save_fact_correction(story_id, "character", "阿青", "作者修正的新事实") == {"ok": True}
    assert committed and tool_cache._cache_get(key) is None

