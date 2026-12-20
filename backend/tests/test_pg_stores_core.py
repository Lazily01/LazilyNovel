"""核心 store（ORM 版）往返测试：analysis_task / chapter_fact / chapter / novel。

integration + skipif：需 TEST_POSTGRES_URL（真实 Postgres + pgvector）。
测试用非 int novel_id 走 legacy 直读路径，不依赖 main_app_bridge。
"""
from __future__ import annotations

import os
import uuid
import asyncio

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
    from src.services import embedding_service
    from src.services.entity_aggregator import chapter_facts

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
    monkeypatch.setattr(embedding_service, "async_session", session_factory)
    monkeypatch.setattr(chapter_facts, "async_session", session_factory)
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


async def test_force_task_is_pending_before_crash_and_only_running_tasks_recover():
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerAnalysisTask, AnalyzerChapter
    from src.db import analysis_task_store as store
    from src.db.database import async_session

    novel_id = await _seed_novel()
    async with async_session() as session:
        await session.execute(
            AnalyzerChapter.__table__.update()
            .where(AnalyzerChapter.novel_id == novel_id)
            .values(analysis_status="completed")
        )
        await session.commit()

    running_id = f"force-{uuid.uuid4().hex[:12]}"
    paused_id = f"manual-pause-{uuid.uuid4().hex[:12]}"
    assert await store.create_task_if_idle(running_id, novel_id, 1, 2, force=True) is None
    async with async_session() as session:
        states = (
            await session.execute(
                select(AnalyzerChapter.analysis_status)
                .where(AnalyzerChapter.novel_id == novel_id)
                .order_by(AnalyzerChapter.chapter_num)
            )
        ).scalars().all()
        assert states == ["pending", "pending"]
        session.add(AnalyzerAnalysisTask(
            id=paused_id, novel_id=novel_id, status="paused",
            chapter_start=1, chapter_end=2,
        ))
        await session.commit()

    recovered_ids = await store.recover_stale_tasks()
    assert running_id in recovered_ids
    assert paused_id not in recovered_ids
    assert (await store.get_task(running_id))["status"] == "paused"
    assert (await store.get_task(paused_id))["status"] == "paused"


async def test_killed_analysis_process_is_resumed_on_api_restart():
    """Process death leaves a running row; a fresh API process resumes only it."""
    import selectors
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path

    import httpx

    from shared.models.analyzer import AnalyzerAnalysisTask, AnalyzerChapter, AnalyzerNovel
    from src.db import analysis_task_store as store
    from src.db.database import async_session

    def wait_marker(process: subprocess.Popen[str], marker: str) -> None:
        assert process.stdout is not None
        lines: list[str] = []
        deadline = time.monotonic() + 20
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    lines.extend(process.stdout.readlines())
                    break
                if selector.select(timeout=0.5):
                    line = process.stdout.readline()
                    lines.append(line)
                    if marker in line:
                        return
        pytest.fail(f"测试子进程未出现 {marker}: {''.join(lines)[-2000:]}")

    novel_id = await _seed_novel()
    paused_novel_id = await _seed_novel()
    running_id = f"crash-{uuid.uuid4().hex[:12]}"
    paused_id = f"user-pause-{uuid.uuid4().hex[:12]}"
    async with async_session() as session:
        await session.execute(
            AnalyzerChapter.__table__.update()
            .where(AnalyzerChapter.novel_id == novel_id)
            .values(analysis_status="completed")
        )
        session.add(AnalyzerAnalysisTask(
            id=paused_id, novel_id=paused_novel_id, status="paused",
            chapter_start=1, chapter_end=2,
        ))
        await session.commit()

    # 子进程不继承父进程的 sys.path：ensure_analysis_engine_importable() 只在当前进程
    # 生效，而 analysis_engine 未必以可编辑包安装（CI 就没装）——不显式给出引擎路径，
    # 子进程 `from src.db import ...` 会直接 ModuleNotFoundError。backend/ 一并加上，
    # 免得子进程还得依赖 cwd。
    backend_root = Path(__file__).resolve().parents[1]
    child_env = {
        **os.environ,
        "DATABASE_URL": TEST_POSTGRES_URL,
        "APP_ENV": "dev",
        "SELFCHECK_ENABLED": "0",
        "PYTHONUNBUFFERED": "1",
        "PYTHONPATH": os.pathsep.join(filter(None, [
            str(backend_root),
            str(backend_root / "analysis_engine"),
            os.environ.get("PYTHONPATH"),
        ])),
    }
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    first_code = f"""
import asyncio
from app import models
from src.db import analysis_task_store

async def main():
    assert await analysis_task_store.create_task_if_idle(
        {running_id!r}, {novel_id!r}, 1, 2, force=True,
    ) is None
    print('MODEL_ENTERED', flush=True)
    await asyncio.Event().wait()

asyncio.run(main())
"""
    second_code = f"""
import uvicorn
from app.services.task_manager import TaskManager
from app.services import memory_facts
from src.db import analysis_task_store

# Only the isolated analyzer DB is in scope; do not recover workspace .tasks files.
TaskManager.recover_stale_tasks = lambda self: 0

async def fake_resume(task_id):
    await analysis_task_store.update_task_status(task_id, 'running')
    print('RESUMED_TASK:' + task_id, flush=True)

memory_facts.resume_fact_extraction = fake_resume
uvicorn.run('app.main:app', host='127.0.0.1', port={port}, log_level='warning')
"""
    processes: list[subprocess.Popen[str]] = []
    try:
        first = subprocess.Popen(
            [sys.executable, "-c", first_code],
            cwd=Path(__file__).resolve().parent.parent,
            env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        processes.append(first)
        wait_marker(first, "MODEL_ENTERED")
        assert (await store.get_task(running_id))["status"] == "running"
        first.kill()  # 只终止本测试创建的精确子进程
        first.wait(timeout=5)
        assert (await store.get_task(running_id))["status"] == "running"

        second = subprocess.Popen(
            [sys.executable, "-c", second_code],
            cwd=Path(__file__).resolve().parent.parent,
            env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        processes.append(second)
        wait_marker(second, f"RESUMED_TASK:{running_id}")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            assert second.poll() is None, "恢复调用后 API 进程提前退出"
            try:
                response = httpx.get(f"http://127.0.0.1:{port}/readyz", timeout=1)
                checks = response.json().get("checks", {})
                if checks.get("db") and checks.get("storage"):
                    break
            except (httpx.RequestError, ValueError):
                pass
            await asyncio.sleep(0.1)
        else:
            pytest.fail("恢复调用后 API 未完成启动")
        assert (await store.get_task(running_id))["status"] == "running"
        assert (await store.get_task(paused_id))["status"] == "paused"
        async with async_session() as session:
            states = (
                await session.execute(
                    AnalyzerChapter.__table__.select().where(
                        AnalyzerChapter.novel_id == novel_id
                    )
                )
            ).all()
            assert all(row.analysis_status == "pending" for row in states)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            if process.stdout is not None:
                process.stdout.close()
        async with async_session() as session:
            await session.execute(
                AnalyzerNovel.__table__.delete().where(
                    AnalyzerNovel.id.in_((novel_id, paused_novel_id))
                )
            )
            await session.commit()


async def test_second_api_instance_cannot_recover_a_live_analysis_task():
    """A second API process must not pause a task owned by the first process."""
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path

    import httpx

    from shared.models.analyzer import AnalyzerNovel
    from src.db import analysis_task_store as store
    from src.db.database import async_session

    def free_port() -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    # 同 test_killed_analysis_process_is_resumed_on_api_restart：子进程不继承父进程的
    # sys.path 注入，引擎路径必须显式给出（CI 未以可编辑包安装 analysis_engine）。
    backend_root = Path(__file__).resolve().parents[1]
    child_env = {
        **os.environ,
        "DATABASE_URL": TEST_POSTGRES_URL,
        "APP_ENV": "dev",
        "SELFCHECK_ENABLED": "0",
        "PYTHONUNBUFFERED": "1",
        "PYTHONPATH": os.pathsep.join(filter(None, [
            str(backend_root),
            str(backend_root / "analysis_engine"),
            os.environ.get("PYTHONPATH"),
        ])),
    }
    child_code = """
import uvicorn
from app.services.task_manager import TaskManager
from app.services import memory_facts
from src.db import analysis_task_store
TaskManager.recover_stale_tasks = lambda self: 0
async def fake_resume(task_id):
    await analysis_task_store.update_task_status(task_id, 'running')
    await analysis_task_store.save_timing_summary(task_id, {'resumed_in_test': True})
memory_facts.resume_fact_extraction = fake_resume
uvicorn.run('app.main:app', host='127.0.0.1', port=PORT, log_level='warning')
"""
    novel_id = None
    first = None
    restarted = None
    try:
        first_port = free_port()
        first = subprocess.Popen(
            [sys.executable, "-c", f"PORT = {first_port}\n{child_code}"],
            cwd=Path(__file__).resolve().parent.parent,
            env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            assert first.poll() is None, "第一个 API 实例启动失败"
            try:
                if httpx.get(f"http://127.0.0.1:{first_port}/readyz", timeout=1).status_code == 200:
                    break
            except httpx.RequestError:
                pass
            await asyncio.sleep(0.1)
        else:
            pytest.fail("第一个 API 实例未就绪")

        novel_id = await _seed_novel()
        task_id = f"live-{uuid.uuid4().hex[:12]}"
        await store.create_task(task_id, novel_id, 1, 2)

        second_port = free_port()
        second = subprocess.run(
            [sys.executable, "-c", f"PORT = {second_port}\n{child_code}"],
            cwd=Path(__file__).resolve().parent.parent,
            env=child_env, capture_output=True, text=True, timeout=20,
        )
        assert second.returncode != 0
        assert "同一数据库已有后端实例在运行" in second.stdout + second.stderr
        assert first.poll() is None
        assert (await store.get_task(task_id))["status"] == "running"

        first.kill()
        first.wait(timeout=5)
        first.stdout.close()
        first = None

        restart_port = free_port()
        restarted = subprocess.Popen(
            [sys.executable, "-c", f"PORT = {restart_port}\n{child_code}"],
            cwd=Path(__file__).resolve().parent.parent,
            env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            assert restarted.poll() is None, "后端重启失败"
            try:
                if httpx.get(f"http://127.0.0.1:{restart_port}/readyz", timeout=1).status_code == 200:
                    break
            except httpx.RequestError:
                pass
            await asyncio.sleep(0.1)
        else:
            pytest.fail("旧实例退出后，新实例未就绪")
        assert (await store.get_task(task_id))["status"] == "running"
        assert (await store.get_latest_task(novel_id))["timing_summary"] == {
            "resumed_in_test": True,
        }
    finally:
        for process in (first, restarted):
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                if process.stdout is not None:
                    process.stdout.close()
        if novel_id is not None:
            async with async_session() as session:
                await session.execute(AnalyzerNovel.__table__.delete().where(AnalyzerNovel.id == novel_id))
                await session.commit()


async def test_chapter_fact_upsert_and_scenes():
    from src.db import analysis_task_store, chapter_fact_store as store
    from src.models.chapter_fact import ChapterFact, CharacterFact, LocationFact

    novel_id = await _seed_novel()
    chapter = await analysis_task_store.get_chapter_content(novel_id, 1)
    assert chapter is not None and chapter["content"] == "<p>正文一</p>"  # store 原样返回正文
    chapter_id = chapter["id"]

    fact = ChapterFact(chapter_id=chapter_id, novel_id=novel_id)
    fact.characters.append(CharacterFact(name="主角"))
    await store.insert_chapter_fact(novel_id, chapter_id, fact, "test-model", 100,
        expected_content=chapter["content"])
    # 再 upsert 一次：仍是 1 行且内容更新
    fact2 = ChapterFact(chapter_id=chapter_id, novel_id=novel_id)
    fact2.locations.append(LocationFact(name="山门", type="地点"))
    await store.insert_chapter_fact(novel_id, chapter_id, fact2, "test-model", 200,
        expected_content=chapter["content"], extraction_trace={"version": 1,
            "source_sha256": __import__("hashlib").sha256(chapter["content"].encode()).hexdigest(),
            "model": "test-model", "stages": [{"stage": "store.input", "data": fact2.model_dump()}]})

    got = await store.get_chapter_fact(novel_id, chapter_id)
    assert got is not None
    assert got["llm_model"] == "test-model"
    assert got["extraction_ms"] == 200
    assert "locations" in got["fact"] and got["fact"]["characters"] == []
    trace = await store.get_extraction_trace(novel_id, 1)
    assert trace["trace"]["stages"][0]["stage"] == "store.input"
    assert trace["source_digest"] == trace["trace"]["source_sha256"]

    all_facts = await store.get_all_chapter_facts(novel_id)
    assert len(all_facts) == 1 and all_facts[0]["chapter_id"] == chapter_id
    assert all_facts[0]["chapter_number"] == 1

    # scenes
    from src.services.foreshadowing_service import source_digest
    await store.update_scenes(novel_id, chapter_id, [{"summary": "场景A"}],
        expected_source_digest=source_digest(chapter["content"]),
        expected_fact_json=got["fact"], expected_content=chapter["content"])
    scenes = await store.get_chapter_scenes(novel_id, chapter_id)
    assert scenes == [{"summary": "场景A"}]
    all_scenes = await store.get_all_scenes(novel_id)
    assert len(all_scenes) == 1 and all_scenes[0]["chapter"] == 1

    from sqlalchemy import update
    from shared.models.analyzer import AnalyzerChapter
    async with store.async_session() as session:
        await session.execute(update(AnalyzerChapter).where(AnalyzerChapter.id == chapter_id).values(chapter_num=29))
        await session.commit()
    assert await store.get_extraction_trace(novel_id, 1) is None
    assert (await store.get_extraction_trace(novel_id, 29))["trace"] == trace["trace"]

    await store.delete_chapter_facts(novel_id, [chapter_id])
    assert await store.get_chapter_fact(novel_id, chapter_id) is None


async def test_fact_replace_preserves_only_scenes_of_the_same_manuscript():
    from sqlalchemy import update
    from shared.models.analyzer import AnalyzerChapter
    from src.db import analysis_task_store, chapter_fact_store as store
    from src.db.database import async_session
    from src.models.chapter_fact import ChapterFact
    from src.services.foreshadowing_service import source_digest

    novel_id = await _seed_novel()
    chapter = await analysis_task_store.get_chapter_content(novel_id, 1)
    chapter_id = chapter["id"]
    body = chapter["content"]
    fact = ChapterFact(chapter_id=1, novel_id=novel_id)
    assert await store.insert_chapter_fact(novel_id, chapter_id, fact, "m", 1,
        expected_content=body)
    scenes = [{"summary": "当前正文的付费精修"}]
    snapshot = (await store.get_chapter_fact(novel_id, chapter_id))["fact"]
    assert await store.update_scenes(novel_id, chapter_id, scenes,
        expected_source_digest=source_digest(body), expected_fact_json=snapshot, expected_content=body)
    # A re-analysis of unchanged text should not throw away a valid refinement.
    assert await store.insert_chapter_fact(novel_id, chapter_id, fact, "m", 2,
        expected_content=body)
    assert await store.get_chapter_scenes(novel_id, chapter_id) == scenes

    changed_body = "<p>正文一已经改写。</p>"
    async with async_session() as db:
        await db.execute(update(AnalyzerChapter).where(AnalyzerChapter.id == chapter_id)
            .values(content=changed_body))
        await db.commit()
    assert await store.insert_chapter_fact(novel_id, chapter_id, fact, "m", 3,
        expected_content=changed_body)
    assert await store.get_chapter_scenes(novel_id, chapter_id) is None
    # An older refinement still finishing after the upsert cannot attach itself.
    assert not await store.update_scenes(novel_id, chapter_id, scenes,
        expected_source_digest=source_digest(body))


async def test_scene_write_waits_for_current_body_lock_and_rejects_late_result():
    from sqlalchemy import select
    from shared.models.analyzer import AnalyzerChapter
    from src.db import analysis_task_store, chapter_fact_store as store
    from src.db.database import async_session
    from src.models.chapter_fact import ChapterFact
    from src.services.foreshadowing_service import source_digest

    novel_id = await _seed_novel()
    chapter = await analysis_task_store.get_chapter_content(novel_id, 1)
    body, chapter_id = chapter["content"], chapter["id"]
    assert await store.insert_chapter_fact(novel_id, chapter_id,
        ChapterFact(chapter_id=1, novel_id=novel_id), "m", 1, expected_content=body)
    snapshot = (await store.get_chapter_fact(novel_id, chapter_id))["fact"]
    async with async_session() as editor:
        row = await editor.scalar(select(AnalyzerChapter)
            .where(AnalyzerChapter.id == chapter_id).with_for_update())
        row.content = "<p>作者正在改稿，旧事实还未同步。</p>"
        old_result = asyncio.create_task(store.update_scenes(novel_id, chapter_id,
            [{"summary": "迟到精修"}], expected_source_digest=source_digest(body),
            expected_fact_json=snapshot, expected_content=body))
        await asyncio.sleep(0.05)
        assert not old_result.done(), "精修写入必须等待当前源正文锁"
        await editor.commit()
    assert await asyncio.wait_for(old_result, timeout=5) is False
    assert await store.get_chapter_scenes(novel_id, chapter_id) is None


async def test_sparse_retry_targets_are_atomic_owned_and_share_normal_task_mutex():
    from shared.models.analyzer import AnalyzerChapter
    from src.db import analysis_task_store as store
    from src.db.database import async_session

    novel_id = await _seed_novel()
    other_novel_id = await _seed_novel()
    async with async_session() as db:
        db.add(AnalyzerChapter(novel_id=novel_id, chapter_num=3, title="第三章", content="正文三"))
        await db.commit()
    bad_id = f"bad-target-{uuid.uuid4().hex[:12]}"
    with pytest.raises(ValueError, match="no longer belong"):
        await store.create_task_if_idle(bad_id, other_novel_id, 1, 3,
            timing_summary={"target_chapters": [1, 3]})
    assert await store.get_task(bad_id) is None

    manual_id, normal_id = f"manual-{uuid.uuid4().hex[:12]}", f"normal-{uuid.uuid4().hex[:12]}"
    manual, normal = await asyncio.gather(
        store.create_task_if_idle(manual_id, novel_id, 1, 3,
            timing_summary={"target_chapters": [1, 3]}),
        store.create_task_if_idle(normal_id, novel_id, 1, 3),
    )
    assert (manual is None) != (normal is None)
    winner = await store.get_task(manual_id if manual is None else normal_id, include_timing=True)
    assert winner["status"] == "running"
    assert winner["timing_summary"] == ({"target_chapters": [1, 3]} if manual is None else None)
    await store.update_task_status(winner["id"], "paused")
    first, second = await asyncio.gather(store.resume_task_if_paused(winner["id"]),
        store.resume_task_if_paused(winner["id"]))
    assert sorted((first, second)) == [False, True]


async def test_fact_insert_rechecks_main_chapter_under_row_lock():
    """An edit committed while extraction runs must win over the stale fact."""
    from sqlalchemy import func, select

    from shared.models.analyzer import AnalyzerChapter, AnalyzerNovel
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus
    from src.db import chapter_fact_store as store
    from src.db.database import async_session
    from src.models.chapter_fact import ChapterFact

    async with async_session() as session:
        user = User(
            id=(await session.scalar(select(func.max(User.id))) or 0) + 1000,
            username=f"fact-lock-{uuid.uuid4().hex[:12]}",
            password_hash="x", role=UserRole.admin, status=UserStatus.active,
        )
        session.add(user)
        await session.flush()
        story = Story(
            id=(await session.scalar(select(func.max(Story.id))) or 0) + 1000,
            title="事实落库锁测试", user_id=user.id,
        )
        session.add(story)
        await session.flush()
        chapter = Chapter(
            id=(await session.scalar(select(func.max(Chapter.id))) or 0) + 1000,
            story_id=story.id, chapter_number=1, title="第一章",
            novel_content="<p>旧正文</p>",
        )
        session.add(chapter)
        session.add(AnalyzerNovel(id=str(story.id), story_id=story.id, title=story.title))
        await session.flush()
        analyzer_chapter = AnalyzerChapter(
            id=(await session.scalar(select(func.max(AnalyzerChapter.id))) or 0) + 1000,
            novel_id=str(story.id), chapter_num=1, title="第一章"
        )
        session.add(analyzer_chapter)
        await session.commit()
        story_id, chapter_id, analyzer_id = story.id, chapter.id, analyzer_chapter.id

    fact = ChapterFact(chapter_id=analyzer_id, novel_id=str(story_id))
    assert await store.insert_chapter_fact(
        str(story_id), analyzer_id, fact, "test-model", 1,
        expected_content="旧正文", task_id="task-old",
    )
    from src.services.foreshadowing_service import source_digest
    async with async_session() as check:
        chapter = await check.get(Chapter, chapter_id)
        assert (chapter.facts_content_hash, chapter.facts_task_id) == (source_digest("旧正文"), "task-old")

    async with async_session() as editor:
        locked = (
            await editor.execute(
                select(Chapter).where(Chapter.id == chapter_id).with_for_update()
            )
        ).scalar_one()
        locked.novel_content = "<p>新正文</p>"
        late_insert = asyncio.create_task(store.insert_chapter_fact(
            str(story_id), analyzer_id, fact, "test-model", 2,
            expected_content="旧正文", task_id="task-late",
        ))
        await asyncio.sleep(0.05)
        assert not late_insert.done(), "正文行被锁住时，旧事实写入应等待"
        await editor.commit()

    assert await asyncio.wait_for(late_insert, timeout=5) is False
    assert (await store.get_chapter_fact(str(story_id), analyzer_id))["extraction_ms"] == 1
    assert await store.insert_chapter_fact(
        str(story_id), analyzer_id, fact, "test-model", 3,
        expected_content="新正文", task_id="task-current",
    )
    assert (await store.get_chapter_fact(str(story_id), analyzer_id))["extraction_ms"] == 3
    async with async_session() as check:
        chapter = await check.get(Chapter, chapter_id)
        assert chapter.novel_content == "<p>新正文</p>"
        assert (chapter.facts_content_hash, chapter.facts_task_id) == (source_digest("新正文"), "task-current")
        # This test's synthetic task IDs must not look like interrupted jobs to
        # the later whole-library recovery test.
        await check.execute(Story.__table__.delete().where(Story.id == story_id))
        await check.execute(User.__table__.delete().where(User.id == user.id))
        await check.commit()


@pytest.mark.parametrize("editor_mode", ["update", "append"])
async def test_setting_fact_write_waits_for_bible_edit_then_rejects_old_source(
    monkeypatch, editor_mode,
):
    """Real PG row/FK locks serialize an old chapter-0 upsert with Bible edits."""
    import json

    from sqlalchemy import func, select, text

    from app.models.analysis_result import AnalysisResult
    from app.services.story_bootstrap import _bible_signature
    from shared.models.analyzer import AnalyzerChapter, AnalyzerNovel
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus
    from src.db import chapter_fact_store as store
    from src.db.database import async_session
    from src.models.chapter_fact import ChapterFact, CharacterFact

    old_bible = {"protagonist": {"name": "旧角色"}}
    new_bible = {"protagonist": {"name": "作者新角色"}}
    async with async_session() as session:
        user = User(
            id=(await session.scalar(select(func.max(User.id))) or 0) + 1000,
            username=f"setting-cas-{uuid.uuid4().hex[:12]}",
            password_hash="x", role=UserRole.admin, status=UserStatus.active,
        )
        session.add(user)
        await session.flush()
        story = Story(
            id=(await session.scalar(select(func.max(Story.id))) or 0) + 1000,
            user_id=user.id, title="第0章来源锁测试",
        )
        session.add(story)
        await session.flush()
        novel_id = str(story.id)
        session.add_all([
            AnalysisResult(
                story_id=story.id, analysis_type="story_blueprint",
                payload='{"version": 1, "premise": "旧规划"}', findings_count=0,
            ),
            AnalysisResult(
                story_id=story.id, analysis_type="story_bible",
                payload=json.dumps(old_bible, ensure_ascii=False), findings_count=0,
            ),
            AnalyzerNovel(id=novel_id, story_id=story.id, title=story.title),
        ])
        await session.flush()
        chapter = AnalyzerChapter(novel_id=novel_id, chapter_num=0, title="设定", is_excluded=True)
        session.add(chapter)
        await session.commit()
        analyzer_id = chapter.id

    new_fact = ChapterFact(
        chapter_id=0, novel_id=novel_id, characters=[CharacterFact(name="作者新角色")],
    )
    old_fact = ChapterFact(
        chapter_id=0, novel_id=novel_id, characters=[CharacterFact(name="旧角色")],
    )
    assert await store.insert_chapter_fact(novel_id, analyzer_id, new_fact, "new-seed", 1)

    original_check = store._planning_source_is_current
    entered = asyncio.Event()
    seed_pid = 0

    async def observed_check(session, *args):
        nonlocal seed_pid
        seed_pid = await session.scalar(text("SELECT pg_backend_pid()"))
        entered.set()
        return await original_check(session, *args)

    monkeypatch.setattr(store, "_planning_source_is_current", observed_check)
    async with async_session() as editor:
        if editor_mode == "update":
            row = await editor.scalar(
                select(AnalysisResult)
                .where(
                    AnalysisResult.story_id == story.id,
                    AnalysisResult.analysis_type == "story_bible",
                )
                .with_for_update()
            )
            row.payload = json.dumps(new_bible, ensure_ascii=False)
        else:
            editor.add(AnalysisResult(
                story_id=story.id, analysis_type="story_bible",
                payload=json.dumps(new_bible, ensure_ascii=False), findings_count=0,
            ))
        await editor.flush()  # Hold the latest row or the parent Story FK KEY SHARE lock.

        late_insert = asyncio.create_task(store.insert_chapter_fact(
            novel_id, analyzer_id, old_fact, "old-seed", 2,
            expected_blueprint_version=1,
            expected_bible_signature=_bible_signature(old_bible),
        ))
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            for _ in range(100):
                async with async_session() as observer:
                    wait_type = await observer.scalar(
                        text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"),
                        {"pid": seed_pid},
                    )
                if wait_type == "Lock":
                    break
                await asyncio.sleep(0.02)
            else:
                pytest.fail("旧事实写入没有等待 PostgreSQL 来源锁")
            assert not late_insert.done()
            await editor.commit()
        finally:
            if editor.in_transaction():
                await editor.rollback()

    assert await asyncio.wait_for(late_insert, timeout=5) is False
    saved = await store.get_chapter_fact(novel_id, analyzer_id)
    assert saved["fact"]["characters"][0]["name"] == "作者新角色"
    assert saved["llm_model"] == "new-seed"


async def test_restart_reconciles_saved_chapter_before_background_sync(monkeypatch):
    """A committed edit survives a crash even if its background sync never ran."""
    from sqlalchemy import create_engine, delete, func
    from sqlalchemy.orm import sessionmaker

    from app.core import database as app_database
    from app.services import memory_facts
    from shared.models.analyzer import (
        AnalyzerAnalysisTask, AnalyzerChapter, AnalyzerNovel,
    )
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus
    from src.db import chapter_fact_store
    from src.models.chapter_fact import ChapterFact
    from src.services import embedding_service

    sync_engine = create_engine(TEST_POSTGRES_URL)
    TestSession = sessionmaker(bind=sync_engine, expire_on_commit=False)
    monkeypatch.setattr(app_database, "SessionLocal", TestSession)
    starts = []

    async def fake_start(
        story_id, chapter_start=None, chapter_end=None, force=False, **_kwargs,
    ):
        starts.append((story_id, chapter_start, chapter_end, force))
        return "recovered-task", None

    async def no_active(_story_id):
        return None

    async def no_vectors(_novel_id, _chapter_num, **_kwargs):
        pass

    monkeypatch.setattr(memory_facts, "start_fact_extraction", fake_start)
    monkeypatch.setattr(memory_facts, "get_active_extraction", no_active)
    monkeypatch.setattr(embedding_service, "delete_chapter_vectors", no_vectors)

    story_id = user_id = None
    try:
        completed_task_id = f"completed-{uuid.uuid4().hex[:12]}"
        with TestSession() as db:
            db.execute(delete(Story).where(Story.title == "中断恢复测试"))
            db.commit()
            user = User(
                id=(db.query(func.max(User.id)).scalar() or 0) + 1000,
                username=f"fact-recover-{uuid.uuid4().hex[:12]}",
                password_hash="x", role=UserRole.admin, status=UserStatus.active,
            )
            db.add(user)
            db.flush()
            story = Story(
                id=(db.query(func.max(Story.id)).scalar() or 0) + 1000,
                title="中断恢复测试", user_id=user.id,
            )
            db.add(story)
            db.flush()
            chapter = Chapter(
                id=(db.query(func.max(Chapter.id)).scalar() or 0) + 1000,
                story_id=story.id, chapter_number=1, title="第一章",
                novel_content="<p>旧正文</p>",
                facts_content_hash=memory_facts._chapter_facts_hash("<p>旧正文</p>"),
                facts_task_id=completed_task_id,
            )
            db.add(chapter)
            db.add(AnalyzerNovel(id=str(story.id), story_id=story.id, title=story.title))
            db.flush()
            analyzer_chapter = AnalyzerChapter(
                id=(db.query(func.max(AnalyzerChapter.id)).scalar() or 0) + 1000,
                novel_id=str(story.id), chapter_num=1, title="第一章",
                analysis_status="completed",
            )
            db.add(analyzer_chapter)
            db.add(AnalyzerAnalysisTask(
                id=completed_task_id, novel_id=str(story.id), status="completed",
                chapter_start=1, chapter_end=1,
            ))
            db.commit()
            story_id, chapter_id, analyzer_id = story.id, chapter.id, analyzer_chapter.id
            user_id = user.id

        fact = ChapterFact(chapter_id=analyzer_id, novel_id=str(story_id))
        assert await chapter_fact_store.insert_chapter_fact(
            str(story_id), analyzer_id, fact, "test-model", 1,
            expected_content="旧正文", task_id=completed_task_id,
        )
        await memory_facts.recover_interrupted_fact_syncs()
        assert [call for call in starts if call[0] == story_id] == []
        with TestSession() as db:
            db.get(AnalyzerAnalysisTask, completed_task_id).status = "paused"
            db.commit()
        await memory_facts.recover_interrupted_fact_syncs()
        assert [call for call in starts if call[0] == story_id] == []
        with TestSession() as db:
            db.get(Chapter, chapter_id).novel_content = "<p>暂停时新正文</p>"
            db.commit()
        await memory_facts.recover_interrupted_fact_syncs()
        assert [call for call in starts if call[0] == story_id] == []
        assert await chapter_fact_store.get_chapter_fact(str(story_id), analyzer_id) is None
        with TestSession() as db:
            current = db.get(Chapter, chapter_id)
            assert current.facts_content_hash == memory_facts._chapter_facts_hash(
                current.novel_content
            )
            assert current.facts_task_id == completed_task_id
            assert db.get(AnalyzerChapter, analyzer_id).analysis_status == "pending"
            db.get(AnalyzerAnalysisTask, completed_task_id).status = "completed"
            db.get(AnalyzerChapter, analyzer_id).analysis_status = "completed"
            db.commit()
        assert await chapter_fact_store.insert_chapter_fact(
            str(story_id), analyzer_id, fact, "test-model", 1,
            expected_content="暂停时新正文", task_id=completed_task_id,
        )
        with TestSession() as db:
            db.get(Chapter, chapter_id).novel_content = "<p>重启后正文</p>"
            db.commit()

        await memory_facts.recover_interrupted_fact_syncs()
        assert [call for call in starts if call[0] == story_id] == [(story_id, 1, 1, True)]
        assert await chapter_fact_store.get_chapter_fact(str(story_id), analyzer_id) is None
        with TestSession() as db:
            current = db.get(Chapter, chapter_id)
            assert current.facts_task_id == "recovered-task"
            assert current.facts_content_hash == memory_facts._chapter_facts_hash(
                current.novel_content
            )

        # 旧版本没有同步指纹的空章，也不能保留历史事实。
        with TestSession() as db:
            current = db.get(Chapter, chapter_id)
            current.novel_content = ""
            current.facts_content_hash = None
            current.facts_task_id = None
            db.commit()
        assert await chapter_fact_store.insert_chapter_fact(
            str(story_id), analyzer_id, fact, "test-model", 1,
        )
        await memory_facts.recover_interrupted_fact_syncs()
        assert await chapter_fact_store.get_chapter_fact(str(story_id), analyzer_id) is None
        assert [call for call in starts if call[0] == story_id] == [(story_id, 1, 1, True)]
    finally:
        if story_id is not None:
            with TestSession() as db:
                db.execute(delete(Story).where(Story.id == story_id))
                db.execute(delete(User).where(User.id == user_id))
                db.commit()
        sync_engine.dispose()


async def test_first_save_pending_marker_recovers_without_sweeping_imports(monkeypatch):
    """A first save has no previous hash or task; its commit marker is recoverable."""
    from sqlalchemy import create_engine, delete, func
    from sqlalchemy.orm import sessionmaker

    from app.core import database as app_database
    from app.services import memory_facts
    from shared.models.chapter import Chapter, FACTS_SYNC_PENDING_HASH
    from shared.models.story import Story
    from shared.models.user import User, UserRole, UserStatus

    sync_engine = create_engine(TEST_POSTGRES_URL)
    TestSession = sessionmaker(bind=sync_engine, expire_on_commit=False)
    monkeypatch.setattr(app_database, "SessionLocal", TestSession)
    starts = []

    async def fake_start(
        story_id, chapter_start=None, chapter_end=None, force=False, **_kwargs,
    ):
        starts.append((story_id, chapter_start, chapter_end, force))
        return "first-save-recovered", None

    async def no_active(_story_id):
        return None

    monkeypatch.setattr(memory_facts, "start_fact_extraction", fake_start)
    monkeypatch.setattr(memory_facts, "get_active_extraction", no_active)

    story_id = user_id = None
    try:
        with TestSession() as db:
            user = User(
                id=(db.query(func.max(User.id)).scalar() or 0) + 1000,
                username=f"first-save-{uuid.uuid4().hex[:12]}",
                password_hash="x", role=UserRole.admin, status=UserStatus.active,
            )
            db.add(user)
            db.flush()
            story = Story(
                id=(db.query(func.max(Story.id)).scalar() or 0) + 1000,
                title="首次保存中断测试", user_id=user.id,
            )
            db.add(story)
            db.flush()
            db.add_all([
                Chapter(
                    story_id=story.id, chapter_number=1, title="待恢复章",
                    novel_content="<p>首次提交的正文。</p>",
                    facts_content_hash=FACTS_SYNC_PENDING_HASH,
                ),
                Chapter(
                    story_id=story.id, chapter_number=2, title="导入章",
                    novel_content="<p>导入正文暂不自动抽取。</p>",
                ),
            ])
            db.commit()
            story_id, user_id = story.id, user.id

        await memory_facts.recover_interrupted_fact_syncs()
        assert [call for call in starts if call[0] == story_id] == [(story_id, 1, 1, True)]
        with TestSession() as db:
            chapters = db.query(Chapter).filter(Chapter.story_id == story_id).order_by(
                Chapter.chapter_number
            ).all()
            assert chapters[0].facts_content_hash == memory_facts._chapter_facts_hash(
                chapters[0].novel_content
            )
            assert chapters[0].facts_task_id == "first-save-recovered"
            assert chapters[1].facts_content_hash is None
            assert chapters[1].facts_task_id is None
    finally:
        if story_id is not None:
            with TestSession() as db:
                db.execute(delete(Story).where(Story.id == story_id))
                db.execute(delete(User).where(User.id == user_id))
                db.commit()
        sync_engine.dispose()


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
