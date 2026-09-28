"""单章事实抽取去重回归（2026-09-22）。

回归背景（实测书 118，9 章）：同一章被抽 2~7 次，单次 12~51s、约 1.4 万 token，
全部花在**同一章重复抽取**上。两条写入路径各自无条件 force=True 起抽取任务：
- 保存正文接口（PUT /api/chapters/{id}/content，每次自动保存都起）
- 写作流水线收尾（conversation_tools/writing/_commit.py）
谁都不记得「这一版正文已经抽过了」，而引擎侧的「跳过已完成章节」在 force=True
时被绕过（重写要重抽，这条语义本身正确）。

现在两条路径都走 memory_facts.sync_chapter_facts，由
chapters.facts_content_hash（已抽过的正文指纹）+ facts_task_id（覆盖本章的引擎
任务，结局现查现判）决定抽还是跳。本文件锁住这张决策表。

跑法：.venv/bin/python -m pytest tests/test_facts_sync_dedup.py -q
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.chapter import Chapter

TITLE = "事实同步去重测试作品"


class Env:
    """一个装着书/章 + 假引擎的沙盒（引擎侧全部 monkeypatch，不碰真库）。"""

    def __init__(self, story_id: int, chapter_id: int, started: list, spawned: list, state: dict):
        self.story_id = story_id
        self.chapter_id = chapter_id
        self.started = started
        self.spawned = spawned
        self.state = state
        self.client = TestClient(app)

    # ── 辅助 ───────────────────────────────────────────────
    def save(self, html: str) -> dict:
        resp = self.client.put(f"/api/chapters/{self.chapter_id}/content", json={"novel_content": html})
        assert resp.status_code == 200, resp.text
        return resp.json()

    def drain(self) -> None:
        """跑掉保存接口 spawn 出来的后台协程（同步跑，测试里可断言）。"""
        jobs, self.spawned[:] = list(self.spawned), []
        for _name, coro in jobs:
            asyncio.run(coro)

    def drop(self) -> None:
        """丢弃未跑的后台协程（不留下 'never awaited' 警告）。"""
        jobs, self.spawned[:] = list(self.spawned), []
        for _name, coro in jobs:
            coro.close()

    def bookkeeping(self) -> tuple[str | None, str | None]:
        with SessionLocal() as db:
            row = (
                db.query(Chapter.facts_content_hash, Chapter.facts_task_id)
                .filter(Chapter.id == self.chapter_id)
                .first()
            )
        return (row[0], row[1]) if row else (None, None)


@pytest.fixture()
def env(monkeypatch):
    from app.core import background
    from app.services import memory_facts
    from src.db import analysis_task_store, chapter_store
    from src.services import embedding_service
    from shared.models.story import Story

    Base.metadata.create_all(bind=engine)
    from shared.models.user import User, UserRole, UserStatus

    with SessionLocal() as db:
        for old_story in db.query(Story).filter(Story.title == TITLE).all():
            db.query(Chapter).filter(Chapter.story_id == old_story.id).delete()
            db.delete(old_story)
        db.query(User).filter(User.id == 1).delete()
        db.commit()
        db.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin, status=UserStatus.active))
        story = Story(title=TITLE, user_id=1)
        db.add(story)
        db.commit()
        db.refresh(story)
        chapter = Chapter(story_id=story.id, chapter_number=1, title="第1章", novel_content=None)
        db.add(chapter)
        db.commit()
        db.refresh(chapter)
        story_id, chapter_id = story.id, chapter.id

    started: list[tuple] = []
    spawned: list[tuple] = []
    # 引擎侧状态：测试用 state 拨动
    state: dict = {
        "active": None,                                     # 正在跑的抽取任务
        "task": {"status": "completed", "chapter_start": 1, "chapter_end": 1},
        "analysis_status": "completed",
        "pending_marks": [],
        "deleted_facts": [],
        "deleted_embeddings": [],
    }

    async def fake_start(_story_id, chapter_start=None, chapter_end=None, force=False):
        started.append((chapter_start, chapter_end, force))
        return f"task-{len(started)}", None

    async def fake_active(_story_id):
        return state["active"]

    async def fake_task(_task_id):
        return state["task"]

    async def fake_chapter_content(_novel_id, _chapter_number):
        return {"analysis_status": state["analysis_status"]}

    async def fake_update_status(novel_id, chapter_number, status):
        state["pending_marks"].append((novel_id, chapter_number, status))

    async def fake_delete_facts(novel_id, chapter_numbers):
        state["deleted_facts"].append((novel_id, chapter_numbers))
        return 1

    async def fake_delete_embedding(novel_id, chapter_number):
        state["deleted_embeddings"].append((novel_id, chapter_number))

    def fake_spawn(coro, name=None):
        spawned.append((name, coro))

    monkeypatch.setattr(memory_facts, "start_fact_extraction", fake_start)
    monkeypatch.setattr(memory_facts, "get_active_extraction", fake_active)
    monkeypatch.setattr(memory_facts, "get_extraction_task", fake_task)
    monkeypatch.setattr(background, "spawn", fake_spawn)
    monkeypatch.setattr(chapter_store, "get_chapter_content", fake_chapter_content)
    monkeypatch.setattr(chapter_store, "delete_chapter_facts", fake_delete_facts)
    monkeypatch.setattr(embedding_service, "delete_chapter_vectors", fake_delete_embedding)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", fake_update_status)

    e = Env(story_id, chapter_id, started, spawned, state)
    try:
        yield e
    finally:
        e.drop()
        e.client.close()


# ─── 决策表 ────────────────────────────────────────────────

def test_first_save_extracts_once_and_records_bookkeeping(env):
    env.save("<p>第一章正文。</p>")
    from shared.models.chapter import FACTS_SYNC_PENDING_HASH

    assert env.bookkeeping() == (FACTS_SYNC_PENDING_HASH, None)
    env.drain()

    assert len(env.started) == 1, "首次保存应起一次抽取"
    assert env.started[0][2] is True, "单章同步必须 force=True（重写要重抽）"
    recorded_hash, recorded_task = env.bookkeeping()
    assert recorded_hash and recorded_task == "task-1", "应记下「这一版已交给 task-1」"


def test_first_save_is_recovered_if_process_stops_before_background_sync(env):
    from app.services.memory_facts import recover_interrupted_fact_syncs

    env.save("<p>第一章正文。</p>")
    env.drop()  # commit 已完成，但后台协程一次也没执行

    assert asyncio.run(recover_interrupted_fact_syncs()) == 1
    assert env.started == [(1, 1, True)]
    assert env.bookkeeping()[1] == "task-1"


def test_memory_status_does_not_claim_blank_pending_or_edited_chapter_is_synced(env, monkeypatch):
    from app.services import memory_facts
    from app.services.memory_facts import get_memory_status
    from shared.models.analyzer import AnalyzerAnalysisTask, AnalyzerNovel
    from src.db import analysis_task_store, chapter_store
    from src.services import entity_aggregator, foreshadowing_service

    async def completed_chapters(_novel_id):
        return [{"chapter_num": 1, "analysis_status": "completed"}]

    async def no_entities(_novel_id):
        return []

    async def no_latest(_novel_id):
        return None

    monkeypatch.setattr(chapter_store, "list_chapters", completed_chapters)
    monkeypatch.setattr(entity_aggregator, "get_all_entities", no_entities)
    monkeypatch.setattr(foreshadowing_service, "get_foreshadowing_list", no_entities)
    monkeypatch.setattr(analysis_task_store, "get_latest_task", no_latest)
    monkeypatch.setattr(memory_facts, "_get_running_task", no_latest)

    assert asyncio.run(get_memory_status(env.story_id))["synced_chapter_numbers"] == []
    env.save("<p>首次正文。</p>")
    assert asyncio.run(get_memory_status(env.story_id))["synced_chapter_numbers"] == []
    env.drain()

    with SessionLocal() as db:
        db.add(AnalyzerNovel(id=str(env.story_id), story_id=env.story_id, title=TITLE))
        db.add(AnalyzerAnalysisTask(
            id="task-1", novel_id=str(env.story_id), status="completed",
            chapter_start=1, chapter_end=1,
        ))
        db.commit()
    assert asyncio.run(get_memory_status(env.story_id))["synced_chapter_numbers"] == [1]

    env.save("<p>改过的正文。</p>")
    assert asyncio.run(get_memory_status(env.story_id))["synced_chapter_numbers"] == []


def test_saving_same_content_again_does_not_extract(env):
    """回归主体：连点保存 / 自动保存不该再掏一次 12~36s 的抽取。"""
    env.save("<p>第一章正文。</p>")
    env.drain()
    assert len(env.started) == 1
    cleared_before_repeat = list(env.state["deleted_facts"])

    env.save("<p>第一章正文。</p>")
    env.drain()
    assert len(env.started) == 1, "内容没变不该重抽（旧行为：每次保存都抽）"
    assert env.state["deleted_facts"] == cleared_before_repeat


def test_html_reserialization_alone_is_not_a_content_change(env):
    """编辑器重排 HTML（换行/缩进）不算改动 —— 别为表示差异重掏一次抽取。"""
    env.save("<p>第一章正文。</p>")
    env.drain()

    env.save("<p>第一章正文。</p>\n<p></p>")
    env.drain()
    assert len(env.started) == 1


def test_editing_content_extracts_again(env):
    env.save("<p>第一章正文。</p>")
    env.drain()
    initial_clears = len(env.state["deleted_facts"])

    env.save("<p>第一章正文，改了。</p>")
    env.drain()
    assert len(env.started) == 2, "正文真的变了就必须重抽（图谱要跟着更新）"
    assert env.state["deleted_facts"][initial_clears:] == [(str(env.story_id), [1])]
    assert env.state["deleted_embeddings"][initial_clears:] == [(str(env.story_id), 1)]


def test_restart_recovers_save_committed_before_background_sync(env):
    """服务在正文 commit 后、spawn 的同步任务运行前退出。"""
    from app.services.memory_facts import recover_interrupted_fact_syncs

    env.save("<p>第一章正文。</p>")
    env.drain()
    initial_clears = len(env.state["deleted_facts"])
    with SessionLocal() as db:
        chapter = db.get(Chapter, env.chapter_id)
        chapter.novel_content = "<p>重启前的新正文。</p>"
        db.commit()

    assert asyncio.run(recover_interrupted_fact_syncs()) == 1
    assert len(env.started) == 2
    assert env.state["deleted_facts"][initial_clears:] == [(str(env.story_id), [1])]
    assert env.bookkeeping()[1] == "task-2"


def test_failed_previous_task_is_not_trusted(env):
    """任务失败/中断 → 记账不认账，下次保存照样重抽（宁可多抽不可漏抽）。"""
    env.save("<p>第一章正文。</p>")
    env.drain()

    env.state["task"] = {"status": "failed", "chapter_start": 1, "chapter_end": 1}
    env.save("<p>第一章正文。</p>")
    env.drain()
    assert len(env.started) == 2


def test_chapter_level_failure_inside_successful_task_is_not_trusted(env):
    """completed_with_errors：任务整体成功 ≠ 本章成功，本章失败要重抽。"""
    env.save("<p>第一章正文。</p>")
    env.drain()

    env.state["task"] = {"status": "completed_with_errors", "chapter_start": 1, "chapter_end": 3}
    env.state["analysis_status"] = "failed"
    env.save("<p>第一章正文。</p>")
    env.drain()
    assert len(env.started) == 2


def test_task_not_covering_this_chapter_is_not_trusted(env):
    """记账里的任务若不含本章（例如只扫了第 5 章），不能拿它跳过本章。"""
    env.save("<p>第一章正文。</p>")
    env.drain()

    env.state["task"] = {"status": "completed", "chapter_start": 5, "chapter_end": 5}
    env.save("<p>第一章正文。</p>")
    env.drain()
    assert len(env.started) == 2


def test_blank_chapter_is_never_extracted(env):
    """空章不抽：无正文时 LLM 会把提示词里的 few-shot 示例当内容抽出来污染事实库。"""
    env.save("<p>（空）</p>")
    env.drain()
    assert env.started == []
    assert env.bookkeeping() == (None, None)


def test_clearing_chapter_removes_old_facts_and_allows_reextract(env):
    env.save("<p>第一章正文。</p>")
    env.drain()
    assert len(env.started) == 1
    initial_clears = len(env.state["deleted_facts"])

    response = env.client.put(
        f"/api/chapters/{env.chapter_id}/content",
        json={"novel_content": "", "allow_blank": True},
    )
    assert response.status_code == 200, response.text
    env.drain()
    assert env.state["deleted_facts"][initial_clears:] == [(str(env.story_id), [1])]
    assert env.state["deleted_embeddings"][initial_clears:] == [(str(env.story_id), 1)]
    assert env.bookkeeping() == (None, None)

    env.save("<p>第一章正文。</p>")
    env.drain()
    assert len(env.started) == 2, "清空后重写原文也必须重新抽取"


def test_clearing_during_extraction_cleans_again_after_task_finishes(env):
    env.save("<p>第一章正文。</p>")
    env.drain()
    initial_clears = len(env.state["deleted_facts"])
    env.state["active"] = {"task_id": "running-task"}

    response = env.client.put(
        f"/api/chapters/{env.chapter_id}/content",
        json={"novel_content": "", "allow_blank": True},
    )
    assert response.status_code == 200, response.text
    env.drain()
    assert len(env.state["deleted_facts"]) == initial_clears + 1
    assert [name for name, _ in env.spawned] == ["deferred-clear-facts-1"]

    env.state["active"] = None
    real_sleep = asyncio.sleep
    monkey_ctx = pytest.MonkeyPatch()
    monkey_ctx.setattr(asyncio, "sleep", lambda _s: real_sleep(0))
    try:
        env.drain()
    finally:
        monkey_ctx.undo()
    assert len(env.state["deleted_facts"]) == initial_clears + 2
    assert env.bookkeeping() == (None, None)


def test_edit_during_extraction_cleans_late_vectors_before_new_task(env):
    env.save("<p>旧正文。</p>")
    env.drain()
    initial_clears = len(env.state["deleted_embeddings"])
    env.state["active"] = {"task_id": "running-task"}

    env.save("<p>新版正文。</p>")
    env.drain()
    assert len(env.state["deleted_embeddings"]) == initial_clears + 1
    assert len(env.started) == 1

    env.state["active"] = None
    real_sleep = asyncio.sleep
    monkey_ctx = pytest.MonkeyPatch()
    monkey_ctx.setattr(asyncio, "sleep", lambda _s: real_sleep(0))
    try:
        env.drain()
    finally:
        monkey_ctx.undo()

    assert len(env.state["deleted_embeddings"]) == initial_clears + 2
    assert len(env.started) == 2


def test_active_task_defers_then_self_heals(env):
    """已有任务在跑：标记 pending + 挂等待者，任务结束后自动补抽（不再丢章）。"""
    env.state["active"] = {"task_id": "running-task"}

    env.save("<p>第一章正文。</p>")
    env.drain()
    assert env.started == [], "有任务在跑时不能抢跑"
    assert env.state["pending_marks"] == [(str(env.story_id), 1, "pending")]
    assert [name for name, _ in env.spawned], "必须挂一个等待者，否则这一章永远不抽"

    # 任务跑完 → 等待者醒来补抽
    env.state["active"] = None
    real_sleep = asyncio.sleep
    monkey_ctx = pytest.MonkeyPatch()
    monkey_ctx.setattr(asyncio, "sleep", lambda _s: real_sleep(0))
    try:
        env.drain()
    finally:
        monkey_ctx.undo()
    assert len(env.started) == 1, "等待者应补抽这一章"


def test_defer_bookkeeping_does_not_claim_content_was_extracted(env):
    """被推迟的那一版不能记成「已抽过」—— 等待者必须还能补抽它。"""
    env.state["active"] = {"task_id": "running-task"}
    env.save("<p>第一章正文。</p>")
    env.drain()

    recorded_hash, recorded_task = env.bookkeeping()
    assert recorded_hash, "推迟时也要记指纹（避免同版本再排一次队）"
    assert recorded_task is None, "推迟时不能记 task，否则等待者会误判为已抽过"
