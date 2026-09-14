"""核心 store（ORM 版）往返测试：analysis_task / chapter_fact / chapter / novel。

integration + skipif：需 TEST_POSTGRES_URL（真实 Postgres + pgvector）。
测试用非 int novel_id 走 legacy 直读路径，不依赖 main_app_bridge。
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not TEST_POSTGRES_URL,
        reason="TEST_POSTGRES_URL 未设置：需要真实 Postgres（含 pgvector）才能跑 store 往返测试",
    ),
]


def _async_url(url: str) -> str:
    for prefix in ("postgresql+psycopg2://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix):]
    return url

@pytest.fixture(autouse=True)
def _pg_env(monkeypatch):
    """指向测试库：跑一次幂等 upgrade head + 把各 store 的 async_session 重绑到测试库。"""
    from alembic import command
    from alembic.config import Config

    from app.core.analysis_engine import ensure_analysis_engine_importable
    from app.core.config import settings

    ensure_analysis_engine_importable()
    from src.db import analysis_task_store, chapter_fact_store, chapter_store, novel_store

    monkeypatch.setattr(settings, "database_url", TEST_POSTGRES_URL)
    cfg = Config()
    cfg.set_main_option("script_location", "alembic")
    cfg.set_main_option("sqlalchemy.url", TEST_POSTGRES_URL)
    command.upgrade(cfg, "head")  # 幂等

    # NullPool keeps pytest-asyncio's per-test event loops from reusing an
    # asyncpg connection created by a previous test loop.
    engine = create_async_engine(
        _async_url(TEST_POSTGRES_URL),
        pool_pre_ping=True,
        poolclass=NullPool,
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    for mod in (analysis_task_store, chapter_fact_store, chapter_store, novel_store):
        monkeypatch.setattr(mod, "async_session", session_factory)
    # database 模块的 async_session 也被测试代码直接 import，一并重绑到测试库
    from src.db import database as _db_mod

    monkeypatch.setattr(_db_mod, "async_session", session_factory)
    yield
    # 进程退出自动回收连接池，无需显式 dispose


def _rid() -> str:
    """非 int novel_id：走 legacy 路径，不触发 main_app_bridge。"""
    return f"legacy-{uuid.uuid4().hex[:12]}"


async def _seed_novel() -> str:
    from shared.models.analyzer import AnalyzerChapter, AnalyzerNovel
    from src.db.database import async_session

    novel_id = _rid()
    async with async_session() as session:
        session.add(AnalyzerNovel(id=novel_id, title="测试小说", total_chapters=2))
        await session.flush()
        session.add(
            AnalyzerChapter(novel_id=novel_id, chapter_num=1, title="第1章", content="<p>正文一</p>", word_count=3)
        )
        session.add(
            AnalyzerChapter(novel_id=novel_id, chapter_num=2, title="第2章", content="<p>正文二</p>", word_count=3)
        )
        await session.commit()
    return novel_id


async def test_task_lifecycle():
    from src.db import analysis_task_store as store

    novel_id = await _seed_novel()
    task_id = f"t-{uuid.uuid4().hex[:12]}"
    await store.create_task(task_id, novel_id, 1, 2)

    task = await store.get_task(task_id)
    assert task is not None
    assert task["novel_id"] == novel_id
    assert task["status"] == "running"
    assert task["current_chapter"] == 1
    assert "timing_summary" not in task  # 键名契约：get_task 不含 timing_summary

    running = await store.get_running_task(novel_id)
    assert running is not None and running["id"] == task_id

    await store.update_task_progress(task_id, 2)
    assert (await store.get_task(task_id))["current_chapter"] == 2

    await store.save_timing_summary(task_id, {"avg_ms": 123})
    latest = await store.get_latest_task(novel_id)
    assert latest is not None and latest["timing_summary"] == {"avg_ms": 123}

    await store.update_task_status(task_id, "completed")
    assert (await store.get_task(task_id))["status"] == "completed"
    assert await store.get_running_task(novel_id) is None  # completed 不再是 running/paused


async def test_chapter_fact_upsert_and_scenes():
    from src.db import analysis_task_store, chapter_fact_store as store
    from src.models.chapter_fact import ChapterFact, CharacterFact, LocationFact

    novel_id = await _seed_novel()
    chapter = await analysis_task_store.get_chapter_content(novel_id, 1)
    assert chapter is not None and chapter["content"] == "<p>正文一</p>"  # store 原样返回正文
    chapter_id = chapter["id"]

    fact = ChapterFact(chapter_id=chapter_id, novel_id=novel_id)
    fact.characters.append(CharacterFact(name="主角"))
    await store.insert_chapter_fact(novel_id, chapter_id, fact, "test-model", 100)
    # 再 upsert 一次：仍是 1 行且内容更新
    fact2 = ChapterFact(chapter_id=chapter_id, novel_id=novel_id)
    fact2.locations.append(LocationFact(name="山门", type="地点"))
    await store.insert_chapter_fact(novel_id, chapter_id, fact2, "test-model", 200)

    got = await store.get_chapter_fact(novel_id, chapter_id)
    assert got is not None
    assert got["llm_model"] == "test-model"
    assert got["extraction_ms"] == 200
    assert "locations" in got["fact"] and got["fact"]["characters"] == []

    all_facts = await store.get_all_chapter_facts(novel_id)
    assert len(all_facts) == 1 and all_facts[0]["chapter_id"] == chapter_id

    # scenes
    await store.update_scenes(novel_id, chapter_id, [{"summary": "场景A"}])
    scenes = await store.get_chapter_scenes(novel_id, chapter_id)
    assert scenes == [{"summary": "场景A"}]
    all_scenes = await store.get_all_scenes(novel_id)
    assert len(all_scenes) == 1 and all_scenes[0]["chapter"] == 1

    await store.delete_chapter_facts(novel_id, [chapter_id])
    assert await store.get_chapter_fact(novel_id, chapter_id) is None


async def test_chapter_legacy_paths_and_user_state():
    from src.db import chapter_store as store

    novel_id = await _seed_novel()

    chapters = await store.list_chapters(novel_id)
    assert [c["chapter_num"] for c in chapters] == [1, 2]
    assert chapters[0]["is_excluded"] == 0

    content = await store.get_chapter_content(novel_id, 2)
    assert content is not None and content["content"] == "<p>正文二</p>" and content["id"] is not None

    # user state upsert
    await store.save_user_state(novel_id, last_chapter=1, scroll_position=0.5, chapter_range="1-2")
    state = await store.get_user_state(novel_id)
    assert state is not None and state["last_chapter"] == 1 and state["scroll_position"] == 0.5
    await store.save_user_state(novel_id, last_chapter=2)
    state = await store.get_user_state(novel_id)
    assert state["last_chapter"] == 2

    # is_excluded 批量
    await store.set_chapters_excluded(novel_id, [1], True)
    chapters = await store.list_chapters(novel_id)
    assert chapters[0]["is_excluded"] == 1
    await store.set_chapters_excluded(novel_id, [1], False)
    chapters = await store.list_chapters(novel_id)
    assert chapters[0]["is_excluded"] == 0 and chapters[0]["analysis_status"] == "pending"

    # 书签
    bm = await store.add_bookmark(novel_id, 1, 0.25, "标记")
    assert bm["chapter_num"] == 1 and bm["note"] == "标记"
    bookmarks = await store.get_bookmarks(novel_id)
    assert len(bookmarks) == 1
    assert await store.delete_bookmark(bm["id"]) is True
    assert await store.get_bookmarks(novel_id) == []


async def test_novel_legacy_and_delete():
    from src.db import chapter_store, novel_store as store

    novel_id = await _seed_novel()
    novel = await store.get_novel(novel_id)
    assert novel is not None and novel["title"] == "测试小说"
    assert novel["is_sample"] == 0

    # delete_chapter_facts（chapter_store 的 chapter_nums 版本）
    from src.db import analysis_task_store, chapter_fact_store
    from src.models.chapter_fact import ChapterFact

    chapter = await analysis_task_store.get_chapter_content(novel_id, 1)
    fact = ChapterFact(chapter_id=chapter["id"], novel_id=novel_id)
    await chapter_fact_store.insert_chapter_fact(novel_id, chapter["id"], fact, "m", 1)
    deleted = await chapter_store.delete_chapter_facts(novel_id, [1])
    assert deleted == 1

    assert await store.delete_novel(novel_id) is True
    assert await store.get_novel(novel_id) is None
