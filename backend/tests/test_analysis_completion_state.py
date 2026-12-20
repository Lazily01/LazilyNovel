"""Task completion and retry summaries must describe current leaf results."""
from types import SimpleNamespace

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from src.db import analysis_task_store
from src.models.chapter_fact import ChapterFact
from src.services.analysis_service import pipeline as module
from src.services.foreshadowing_service import source_digest


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "stored_source", "content", "excluded", "title", "missing", "expected"), [
    ("pending", "正文当前版本。", "正文当前版本。", False, "第一章", False, "incomplete"),
    ("processing", "正文当前版本。", "正文当前版本。", False, "第一章", False, "incomplete"),
    ("completed", "过期的正文。", "正文当前版本。", False, "第一章", False, "incomplete"),
    ("completed", None, "正文当前版本。", False, "第一章", False, "incomplete"),
    ("completed", "正文当前版本。", "正文当前版本。", False, "第一章", False, "succeeded"),
    ("done", "正文当前版本。", "正文当前版本。", False, "第一章", False, "succeeded"),
    ("failed", "正文当前版本。", "正文当前版本。", False, "第一章", False, "failed"),
    ("pending", None, "", False, "第一章", False, "skipped"),
    ("pending", "正文当前版本。", "正文当前版本。", True, "第一章", False, "skipped"),
    ("pending", "正文当前版本。", "正文当前版本。", False, "后记", False, "skipped"),
    ("pending", None, "正文当前版本。", False, "第一章", True, "skipped"),
])
async def test_retry_done_does_not_count_pending_or_old_facts_as_success(
    monkeypatch, status, stored_source, content, excluded, title, missing, expected,
):
    messages = []

    async def no_result(*_args, **_kwargs):
        return None

    async def load(*_args, **_kwargs):
        return [ChapterFact(novel_id="qa", chapter_id=1, source_digest=source_digest(stored_source))] if stored_source else []

    async def chapter(*_args):
        return (None if missing else {"chapter_num": 1, "analysis_status": status, "content": content,
                "is_excluded": excluded, "title": title})

    async def task(*_args):
        return {"status": "completed_with_errors"}

    async def broadcast(_novel, message):
        messages.append(message)

    monkeypatch.setattr(module, "_load_chapter_facts", load)
    monkeypatch.setattr(analysis_task_store, "get_chapter_content", chapter)
    monkeypatch.setattr(analysis_task_store, "get_task", task)
    monkeypatch.setattr(module.manager, "broadcast", broadcast)
    analysis = module.PipelineMixin()
    analysis._run_loop_inner = no_result
    analysis._active_loops = set()
    analysis._task_signals = {}
    analysis._live_timing = {}
    analysis._retry_progress = {"qa": {"task_id": "task"}}
    await analysis._run_loop("task", "qa", 1, 1, target_chapters=[1])
    result = next(message for message in messages if message["type"] == "retry_done")
    assert result[expected] == 1
    assert sum(result[field] for field in ("succeeded", "failed", "incomplete", "skipped")) == result["total"] == 1
    assert analysis._retry_progress == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("task_status", ["running", "paused", "cancelled", "abandoned"])
async def test_retry_done_requires_a_confirmed_terminal_task_status(monkeypatch, task_status):
    messages = []

    async def no_result(*_args, **_kwargs):
        return None

    async def task(*_args):
        return {"status": task_status}

    async def broadcast(_novel, message):
        messages.append(message)

    monkeypatch.setattr(analysis_task_store, "get_task", task)
    monkeypatch.setattr(module.manager, "broadcast", broadcast)
    analysis = module.PipelineMixin()
    analysis._run_loop_inner = no_result
    analysis._active_loops = set()
    analysis._task_signals = {}
    analysis._live_timing = {}
    analysis._retry_progress = {"qa": {"task_id": "task"}}
    await analysis._run_loop("task", "qa", 1, 1, target_chapters=[1])
    assert not any(message["type"] == "retry_done" for message in messages)


@pytest.mark.asyncio
async def test_unfinished_query_failure_is_an_error_and_never_completed(monkeypatch):
    statuses, messages = [], []

    async def no_result(*_args, **_kwargs):
        return None

    async def empty(*_args, **_kwargs):
        return []

    async def chapter(*_args):
        return {"id": 7, "chapter_num": 1, "content": "", "analysis_status": "pending",
                "title": "第一章", "is_excluded": False}

    async def broken(*_args):
        raise RuntimeError("status query unavailable")

    async def set_status(_task, status):
        statuses.append(status)
        return True

    async def broadcast(_novel, message):
        messages.append(message)

    for name in ("update_task_progress", "update_chapter_analysis_status", "append_timing_errors"):
        monkeypatch.setattr(analysis_task_store, name, no_result)
    monkeypatch.setattr(analysis_task_store, "get_chapter_content", chapter)
    monkeypatch.setattr(analysis_task_store, "get_unfinished_chapters", broken)
    monkeypatch.setattr(analysis_task_store, "update_task_status", set_status)
    monkeypatch.setattr(analysis_task_store, "finalize_task_if_running", set_status)
    monkeypatch.setattr(module, "_load_chapter_facts", empty)
    monkeypatch.setattr(module, "_is_cloud_endpoint", lambda: False)
    monkeypatch.setattr(module.world_structure_store, "load", no_result)
    monkeypatch.setattr(module.novel_store, "get_novel", no_result)
    monkeypatch.setattr(module.manager, "broadcast", broadcast)
    analysis = module.PipelineMixin()
    analysis._active_loops = set()
    analysis._task_signals = {}
    analysis._live_timing = {}
    analysis._broadcast_stage = no_result
    analysis.context_builder = SimpleNamespace(build=no_result)
    await analysis._run_loop("task", "qa", 1, 1)
    assert statuses == ["completed_with_errors"]
    assert not any(message.get("status") == "completed" for message in messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("user_status", ["paused", "cancelled"])
async def test_pause_or_cancel_committed_after_final_signal_check_wins_the_database_race(monkeypatch, user_status):
    messages = []
    state = {"status": "running", "cas_attempts": 0}

    async def no_result(*_args, **_kwargs):
        return None

    async def empty(*_args, **_kwargs):
        return []

    async def chapter(*_args):
        return {"id": 7, "chapter_num": 1, "content": "", "analysis_status": "completed",
                "title": "第一章", "is_excluded": False}

    async def unfinished(*_args):
        # The last in-process signal check has already run. Another worker's
        # pause/cancel changes the database before this task's terminal write.
        state["status"] = user_status
        return []

    async def task(*_args):
        return {"status": state["status"]}

    async def broadcast(_novel, message):
        messages.append(message)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def execute(self, statement):
            compiled = statement.compile()
            assert "analyzer_analysis_tasks.status = :status_1" in str(compiled)
            assert compiled.params["status_1"] == "running"
            state["cas_attempts"] += 1
            if state["status"] != "running":
                return SimpleNamespace(rowcount=0)
            state["status"] = compiled.params["status"]
            return SimpleNamespace(rowcount=1)

        async def commit(self):
            pass

    for name in ("update_task_progress", "update_chapter_analysis_status", "append_timing_errors"):
        monkeypatch.setattr(analysis_task_store, name, no_result)
    monkeypatch.setattr(analysis_task_store, "get_chapter_content", chapter)
    monkeypatch.setattr(analysis_task_store, "get_unfinished_chapters", unfinished)
    monkeypatch.setattr(analysis_task_store, "get_task", task)
    monkeypatch.setattr(analysis_task_store, "async_session", Session)
    monkeypatch.setattr(module, "_load_chapter_facts", empty)
    monkeypatch.setattr(module, "_is_cloud_endpoint", lambda: False)
    monkeypatch.setattr(module.world_structure_store, "load", no_result)
    monkeypatch.setattr(module.novel_store, "get_novel", no_result)
    monkeypatch.setattr(module.manager, "broadcast", broadcast)
    analysis = module.PipelineMixin()
    analysis._active_loops = set()
    analysis._task_signals = {"task": "running"}
    analysis._live_timing = {}
    analysis._retry_progress = {}
    analysis._broadcast_stage = no_result
    analysis.context_builder = SimpleNamespace(build=no_result)
    await analysis._run_loop("task", "qa", 1, 1, target_chapters=[1])
    assert state == {"status": user_status, "cas_attempts": 1}
    assert not any(message.get("type") == "retry_done" for message in messages)
    assert not any(message.get("type") == "task_status" and message.get("status") in
                   ("completed", "completed_with_errors") for message in messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal_status", ["completed", "completed_with_errors"])
async def test_terminal_compare_and_set_publishes_only_one_running_task(monkeypatch, terminal_status):
    state = {"status": "running", "commits": 0}

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def execute(self, statement):
            compiled = statement.compile()
            assert compiled.params["id_1"] == "task"
            assert compiled.params["status_1"] == "running"
            if state["status"] != "running":
                return SimpleNamespace(rowcount=0)
            state["status"] = compiled.params["status"]
            return SimpleNamespace(rowcount=1)

        async def commit(self):
            state["commits"] += 1

    monkeypatch.setattr(analysis_task_store, "async_session", Session)
    assert await analysis_task_store.finalize_task_if_running("task", terminal_status)
    assert not await analysis_task_store.finalize_task_if_running("task", "completed")
    assert state == {"status": terminal_status, "commits": 2}
