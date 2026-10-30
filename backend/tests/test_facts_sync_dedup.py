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
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from shared.models.chapter import Chapter

TITLE = "事实同步去重测试作品"


def test_fact_ledger_hash_uses_exact_model_plaintext_version():
    import hashlib
    from app.services.memory_facts import _chapter_facts_hash
    from src.db.main_app_bridge import html_to_plain

    text = "<p>阿青&amp;老周。</p><p>下一段。</p>"
    assert _chapter_facts_hash(text) == hashlib.sha256(html_to_plain(text).encode()).hexdigest()
    assert _chapter_facts_hash("<p>正文。</p>") == _chapter_facts_hash("<p><strong>正文。</strong></p>")
    assert _chapter_facts_hash("<p>前段。</p><p>后段。</p>") != _chapter_facts_hash("<p>前段。后段。</p>")


@pytest.mark.asyncio
async def test_matching_fact_migrates_old_ledger_without_model_or_deletion(monkeypatch):
    from types import SimpleNamespace
    from app.services import memory_facts

    source = "<p>本章的旧账本仍对应这一版原文。</p>"
    current_digest = memory_facts._chapter_facts_hash(source)
    monkeypatch.setattr(memory_facts, "_read_chapter_sync_state", lambda *args: (source, "0" * 40, "old-completed-task"))

    async def fact(*args):
        return SimpleNamespace(source_digest=current_digest)

    async def covered(*args):
        return True

    async def forbidden(*args, **kwargs):
        raise AssertionError("指纹仍对应当前原文，不应清理或重新调用模型")

    written = []
    monkeypatch.setattr(memory_facts, "get_chapter_memory_fact", fact)
    monkeypatch.setattr(memory_facts, "_extraction_covers_chapter", covered)
    monkeypatch.setattr(memory_facts, "_clear_chapter_memory", forbidden)
    monkeypatch.setattr(memory_facts, "start_fact_extraction", forbidden)
    monkeypatch.setattr(memory_facts, "_write_chapter_sync_state", lambda *args, **kwargs: written.append((args, kwargs)))
    action, _ = await memory_facts.sync_chapter_facts(9, 1)
    assert action == "skip_unchanged"
    assert written == [((9, 1), {"content_hash": current_digest, "task_id": "old-completed-task", "expected_content": source})]


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded_task", ["failed-upgrade-task", None])
async def test_auto_sync_keeps_same_source_paid_fact_while_retrying_failed_upgrade(monkeypatch, recorded_task):
    from app.services import memory_facts

    source = "<p>宁安仍在屋内等消息。</p>"
    digest = memory_facts._chapter_facts_hash(source)
    monkeypatch.setattr(memory_facts, "_read_chapter_sync_state", lambda *_args: (source, digest, recorded_task))

    async def current_fact(*_args):
        return SimpleNamespace(source_digest=digest)

    async def uncovered(*_args):
        return False

    async def no_active(*_args):
        return None

    async def forbidden_clear(*_args):
        raise AssertionError("同版旧付费事实不能被失败任务的账本清理")

    starts = []
    async def start(*args, **kwargs):
        starts.append((args, kwargs))
        return "review-retry-task", ""

    monkeypatch.setattr(memory_facts, "get_chapter_memory_fact", current_fact)
    monkeypatch.setattr(memory_facts, "_extraction_covers_chapter", uncovered)
    monkeypatch.setattr(memory_facts, "get_active_extraction", no_active)
    monkeypatch.setattr(memory_facts, "_clear_chapter_memory", forbidden_clear)
    monkeypatch.setattr(memory_facts, "start_fact_extraction", start)
    monkeypatch.setattr(memory_facts, "_write_chapter_sync_state", lambda *_args, **_kwargs: None)
    action, _ = await memory_facts.sync_chapter_facts(9, 1)
    assert action == "started" and len(starts) == 1


def test_same_source_save_while_extracting_keeps_task_ledger_and_does_not_restart_after_completion(env):
    env.save("<p>宁安在窗边等消息。</p>")
    env.drain()
    env.state["analysis_status"] = "pending"
    env.state["task"] = {"status": "running", "chapter_start": 1, "chapter_end": 1}
    env.state["active"] = {"task_id": "task-1", "status": "running"}
    env.save("<p>宁安在窗边等消息。</p>")
    env.drain()
    assert env.bookkeeping()[1] == "task-1"
    assert env.state["pending_marks"] == []
    env.state["active"] = None
    env.state["analysis_status"] = "completed"
    env.state["task"]["status"] = "completed"
    real_sleep = asyncio.sleep
    monkey_ctx = pytest.MonkeyPatch()
    monkey_ctx.setattr(asyncio, "sleep", lambda _seconds: real_sleep(0))
    try:
        env.drain()
    finally:
        monkey_ctx.undo()
    assert len(env.started) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded_task", ["active-task", "previous-successful-task"])
async def test_repeated_save_keeps_semantic_failed_leaf_visible_until_review_retry(monkeypatch, recorded_task):
    from app.services import memory_facts
    from app.core import background
    from src.db import chapter_store, analysis_task_store

    source = "<p>宁安在门外等候。</p>"
    digest = memory_facts._chapter_facts_hash(source)
    monkeypatch.setattr(memory_facts, "_read_chapter_sync_state", lambda *_args: (source, digest, recorded_task))

    async def fact(*_args):
        return SimpleNamespace(source_digest=digest)

    async def uncovered(*_args):
        return False

    async def active(*_args):
        return {"task_id": "active-task", "status": "running"}

    async def leaf(*_args):
        return {"analysis_status": "failed", "error_type": "semantic_review"}

    async def forbidden_mark(*_args, **_kwargs):
        raise AssertionError("重复保存不能擦掉等待复核的失败标记")

    def queued(coro, **_kwargs):
        coro.close()

    written = []
    monkeypatch.setattr(memory_facts, "get_chapter_memory_fact", fact)
    monkeypatch.setattr(memory_facts, "_extraction_covers_chapter", uncovered)
    monkeypatch.setattr(memory_facts, "get_active_extraction", active)
    monkeypatch.setattr(chapter_store, "get_chapter_content", leaf)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", forbidden_mark)
    monkeypatch.setattr(background, "spawn", queued)
    monkeypatch.setattr(memory_facts, "_write_chapter_sync_state", lambda *_args, **kwargs: written.append(kwargs))
    assert (await memory_facts.sync_chapter_facts(9, 1))[0] == "deferred"
    assert written == []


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
        # 本文件测事实同步，不测版本锁；用显式迁移口跳过 CAS。
        resp = self.client.put(
            f"/api/chapters/{self.chapter_id}/content",
            json={"novel_content": html, "force_unversioned": True},
        )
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
        from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact, AnalyzerNovel

        for old_story in db.query(Story).filter(Story.title == TITLE).all():
            novel_id = str(old_story.id)
            db.query(AnalyzerChapterFact).filter(
                AnalyzerChapterFact.novel_id == novel_id
            ).delete()
            db.query(AnalyzerChapter).filter(
                AnalyzerChapter.novel_id == novel_id
            ).delete()
            db.query(AnalyzerNovel).filter(AnalyzerNovel.id == novel_id).delete()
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
        "has_fact": False,
    }

    async def fake_start(_story_id, chapter_start=None, chapter_end=None, force=False, deep_review=None):
        started.append((chapter_start, chapter_end, force))
        state.setdefault("deep_review_flags", []).append(deep_review)
        content, _, _ = memory_facts._read_chapter_sync_state(_story_id, chapter_start)
        state["fact_digest"] = memory_facts._chapter_facts_hash(content)
        state["has_fact"] = True
        return f"task-{len(started)}", None

    async def fake_active(_story_id):
        return state["active"]

    async def fake_task(_task_id):
        return state["task"]

    async def fake_chapter_content(_novel_id, _chapter_number):
        return {"analysis_status": state["analysis_status"]}

    async def fake_fact(_story_id, _chapter_number):
        if not state["has_fact"]:
            return None
        content, _, _ = memory_facts._read_chapter_sync_state(_story_id, _chapter_number)
        digest = state.get("fact_digest")
        if digest != memory_facts._chapter_facts_hash(content):
            return None  # 集中加载器拒绝来源已变的事实。
        return SimpleNamespace(source_digest=digest)

    async def fake_update_status(novel_id, chapter_number, status):
        state["pending_marks"].append((novel_id, chapter_number, status))

    async def fake_delete_facts(novel_id, chapter_numbers, **kwargs):
        expected = kwargs.get("expected_content")
        if expected is not None:
            from src.db.main_app_bridge import html_to_plain
            current, _, _ = memory_facts._read_chapter_sync_state(story_id, chapter_numbers[0])
            if html_to_plain(current) != expected:
                raise ValueError("正文在旧记忆清理前已经变化")
        state["deleted_facts"].append((novel_id, chapter_numbers))
        state["has_fact"] = False
        return 1

    async def fake_delete_embedding(novel_id, chapter_number, **_kwargs):
        state["deleted_embeddings"].append((novel_id, chapter_number))

    def fake_spawn(coro, name=None):
        spawned.append((name, coro))

    monkeypatch.setattr(memory_facts, "start_fact_extraction", fake_start)
    monkeypatch.setattr(memory_facts, "get_active_extraction", fake_active)
    monkeypatch.setattr(memory_facts, "get_extraction_task", fake_task)
    monkeypatch.setattr(memory_facts, "get_chapter_memory_fact", fake_fact)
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
    assert env.state["deep_review_flags"] == [False], "写后同步只跑主抽取，深度复核留给升级/补抽"
    recorded_hash, recorded_task = env.bookkeeping()
    assert recorded_hash and recorded_task == "task-1", "应记下「这一版已交给 task-1」"


def test_first_save_is_recovered_if_process_stops_before_background_sync(env):
    from app.services.memory_facts import recover_interrupted_fact_syncs

    env.save("<p>第一章正文。</p>")
    env.drop()  # commit 已完成，但后台协程一次也没执行

    assert asyncio.run(recover_interrupted_fact_syncs()) == 1
    assert env.started == [(1, 1, True)]
    assert env.bookkeeping()[1] == "task-1"


@pytest.mark.parametrize("changed", [False, True])
def test_startup_does_not_repay_an_unchanged_terminal_semantic_failure(monkeypatch, changed):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core import database
    from app.services import memory_facts
    from shared.models.analyzer import AnalyzerAnalysisTask, AnalyzerChapter, AnalyzerNovel
    from shared.models.story import Story

    isolated_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(isolated_engine)
    isolated_session = sessionmaker(bind=isolated_engine)
    monkeypatch.setattr(database, "SessionLocal", isolated_session)
    source = "<p>原稿等待复核。</p>"
    with isolated_session() as db:
        db.add(Story(id=901, title=TITLE))
        db.flush()
        db.add(Chapter(id=901, story_id=901, chapter_number=1, novel_content=source,
            facts_content_hash=memory_facts._chapter_facts_hash(source), facts_task_id="semantic-failed"))
        db.add(AnalyzerNovel(id="901", story_id=901, title=TITLE))
        db.flush()
        db.add(AnalyzerAnalysisTask(id="semantic-failed", novel_id="901",
            status="completed_with_errors", chapter_start=1, chapter_end=1))
        db.add(AnalyzerChapter(id=901, novel_id="901", chapter_num=1, title="第一章",
            analysis_status="failed", error_type="semantic_review"))
        db.flush()
        db.get(Chapter, 901).facts_content_hash = memory_facts._chapter_facts_hash(source)
        db.get(Chapter, 901).facts_task_id = "semantic-failed"
        if changed:
            db.get(Chapter, 901).novel_content = "<p>已经修改的原稿。</p>"
        db.commit()
    calls = []

    async def sync(*args):
        calls.append(args)
        return "started", "test-only"

    monkeypatch.setattr(memory_facts, "sync_chapter_facts", sync)
    assert asyncio.run(memory_facts.recover_interrupted_fact_syncs()) == int(changed)
    assert calls == ([(901, 1)] if changed else [])
    isolated_engine.dispose()


def test_memory_status_does_not_claim_blank_pending_or_edited_chapter_is_synced(env, monkeypatch):
    from app.services import memory_facts
    from app.services.memory_facts import get_memory_status
    from shared.models.analyzer import AnalyzerAnalysisTask, AnalyzerNovel
    from src.db import analysis_task_store, chapter_store
    from src.services import entity_aggregator, foreshadowing_service
    from src.services.entity_aggregator import chapter_facts

    async def completed_chapters(_novel_id):
        return [{"chapter_num": 1, "analysis_status": "completed"}]

    async def no_entities(_novel_id):
        return []

    async def no_latest(_novel_id):
        return None

    monkeypatch.setattr(chapter_store, "list_chapters", completed_chapters)
    monkeypatch.setattr(entity_aggregator, "get_all_entities", no_entities)
    monkeypatch.setattr(foreshadowing_service, "get_foreshadowing_list", no_entities)
    monkeypatch.setattr(chapter_facts, "_load_chapter_facts", no_entities)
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
        json={"novel_content": "", "allow_blank": True, "force_unversioned": True},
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
        json={"novel_content": "", "allow_blank": True, "force_unversioned": True},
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


@pytest.mark.parametrize("failure", ["missing_fact", "different_source"])
def test_completed_task_cannot_skip_deleted_or_stale_facts(env, failure):
    env.save("<p>已经写完的正文。</p>")
    env.drain()
    assert len(env.started) == 1
    if failure == "missing_fact":
        env.state["has_fact"] = False
    else:
        env.state["fact_digest"] = "stale-source"
    env.save("<p>已经写完的正文。</p>")
    env.drain()
    assert len(env.started) == 2


@pytest.mark.parametrize("overall_status", ["running", "processing", "paused"])
def test_completed_current_leaf_reused_while_other_task_leaves_are_active(env, overall_status):
    from app.services.memory_facts import sync_chapter_facts

    env.save("<p>第一章已经完整提取的正文。</p>")
    env.drain()
    previous_ledger = env.bookkeeping()
    previous_clears = len(env.state["deleted_facts"])
    env.state["task"]["status"] = overall_status
    env.state["active"] = {"task_id": "task-1", "status": overall_status}
    action, _ = asyncio.run(sync_chapter_facts(env.story_id, 1))
    assert action == "skip_unchanged"
    assert env.bookkeeping() == previous_ledger
    assert len(env.started) == 1
    assert len(env.state["deleted_facts"]) == previous_clears
    assert env.state["pending_marks"] == []
    assert env.spawned == []
    assert env.state["task"]["status"] == overall_status


@pytest.mark.parametrize("failure", ["failed_leaf", "changed_body"])
def test_incomplete_or_changed_leaf_during_active_task_stays_pending(env, failure):
    from app.services.memory_facts import sync_chapter_facts

    env.save("<p>已提取旧版正文。</p>")
    env.drain()
    env.state["task"]["status"] = "running"
    env.state["active"] = {"task_id": "task-1", "status": "running"}
    if failure == "failed_leaf":
        env.state["analysis_status"] = "failed"
    else:
        with SessionLocal() as db:
            db.get(Chapter, env.chapter_id).novel_content = "<p>作者更新的正文。</p>"
            db.commit()
    action, _ = asyncio.run(sync_chapter_facts(env.story_id, 1))
    assert action == "deferred"
    assert len(env.started) == 1
    assert env.state["pending_marks"] == [(str(env.story_id), 1, "pending")]
    assert env.bookkeeping()[1] is None
    assert env.state["task"]["status"] == "running"
