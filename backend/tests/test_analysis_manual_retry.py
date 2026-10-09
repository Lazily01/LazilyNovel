"""Manual retries use one book lease and preserve sparse targets on recovery."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


@pytest.fixture
def retry_harness(monkeypatch):
    from src.db import analysis_task_store
    from src.services.analysis_service import retry, task_control

    state = SimpleNamespace(active=None, leases=[], rows=[SimpleNamespace(chapter_num=1, title="第一章"),
        SimpleNamespace(chapter_num=3, title="第三章")], queued=[], runs=[], prescans=[], statuses=[], gate=None,
        query_entered=asyncio.Event(), saved=None, task=None)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def execute(self, _statement):
            state.query_entered.set()
            if state.gate is not None:
                await state.gate.wait()
            return SimpleNamespace(all=lambda: state.rows)

    async def lease(task_id, novel_id, start, end, force=False, timing_summary=None):
        await asyncio.sleep(0)
        state.leases.append((task_id, novel_id, start, end, timing_summary))
        if state.active is not None:
            return {"id": state.active}
        state.active = task_id
        state.saved = timing_summary
        return None

    async def set_status(task_id, status):
        state.statuses.append((task_id, status))

    async def get_task(_task_id, **_kwargs):
        return state.task

    async def resume_once(task_id):
        if state.active is not None:
            return False
        state.active = task_id
        state.statuses.append((task_id, "running"))
        return True

    async def broadcast(*_args):
        pass

    def queue(coro, **_kwargs):
        state.queued.append(coro)

    class Service(task_control.TaskControlMixin, retry.RetryMixin):
        def __init__(self):
            self._retry_progress = {}
            self._task_signals = {}
            self._active_loops = set()

        async def _ensure_prescan(self, novel_id):
            state.prescans.append(novel_id)

        async def _run_loop(self, *args, **kwargs):
            state.runs.append((args, kwargs))

    monkeypatch.setattr(retry, "async_session", Session)
    monkeypatch.setattr(analysis_task_store, "create_task_if_idle", lease)
    monkeypatch.setattr(analysis_task_store, "update_task_status", set_status)
    monkeypatch.setattr(analysis_task_store, "get_task", get_task)
    monkeypatch.setattr(analysis_task_store, "resume_task_if_paused", resume_once)
    monkeypatch.setattr(retry.manager, "broadcast", broadcast)
    monkeypatch.setattr(retry, "spawn", queue)
    monkeypatch.setattr(task_control, "spawn", queue)
    state.service = Service()
    state.service_class = Service
    try:
        yield state
    finally:
        for coro in state.queued:
            coro.close()


async def test_double_click_reserves_before_first_database_await(retry_harness):
    state = retry_harness
    state.gate = asyncio.Event()
    first = asyncio.create_task(state.service.retry_failed_chapters("own-book"))
    await state.query_entered.wait()
    with pytest.raises(ValueError, match="已有重试"):
        await state.service.retry_failed_chapters("own-book")
    state.gate.set()
    result = await first
    assert result["retried"] == 2
    assert state.saved == {"target_chapters": [1, 3]}
    assert len(state.leases) == len(state.queued) == 1
    await state.queued.pop()
    assert state.runs[0][1]["target_chapters"] == [1, 3]


@pytest.mark.parametrize("order", ["manual_first", "normal_first", "simultaneous"])
async def test_manual_and_normal_start_share_the_same_atomic_book_lease(retry_harness, order):
    state = retry_harness
    other = state.service_class()  # separate server/service instance
    if order == "manual_first":
        await state.service.retry_failed_chapters("own-book")
        with pytest.raises(ValueError, match="active task"):
            await other.start("own-book", 1, 3)
        assert state.prescans == []
    elif order == "normal_first":
        await other.start("own-book", 1, 3)
        with pytest.raises(ValueError, match="已有分析"):
            await state.service.retry_failed_chapters("own-book")
        assert state.prescans == ["own-book"]
    else:
        results = await asyncio.gather(state.service.retry_failed_chapters("own-book"),
            other.start("own-book", 1, 3), return_exceptions=True)
        assert sum(isinstance(result, ValueError) for result in results) == 1
        assert len(state.prescans) <= 1
    assert len(state.queued) == 1


async def test_resume_uses_original_sparse_targets_so_gap_is_never_billed(retry_harness):
    state = retry_harness
    state.task = {"id": "retry-job", "novel_id": "own-book", "status": "paused",
        "chapter_start": 1, "chapter_end": 3, "current_chapter": 3,
        "timing_summary": {"target_chapters": [1, 3]}}
    await state.service.resume("retry-job")
    await state.queued.pop()
    args, kwargs = state.runs[0]
    assert args == ("retry-job", "own-book", 1, 3)
    assert kwargs["target_chapters"] == [1, 3]
    assert state.service._retry_progress["own-book"]["total"] == 2


async def test_invalid_saved_selection_stays_paused_and_makes_no_calls(retry_harness):
    state = retry_harness
    state.task = {"id": "retry-job", "novel_id": "own-book", "status": "paused",
        "chapter_start": 1, "chapter_end": 3, "current_chapter": 3,
        "timing_summary": {"target_chapters": [1, 99]}}
    with pytest.raises(ValueError, match="Invalid stored"):
        await state.service.resume("retry-job")
    assert state.statuses == state.queued == []


async def test_no_failed_targets_releases_reservation_without_a_new_job(retry_harness):
    state = retry_harness
    state.rows = []
    assert await state.service.retry_failed_chapters("own-book") == {"retried": 0, "total": 0}
    assert state.service._retry_progress == {}
    assert state.leases == state.queued == []


async def test_two_concurrent_resumes_dispatch_only_once(retry_harness):
    state = retry_harness
    state.task = {"id": "retry-job", "novel_id": "own-book", "status": "paused",
        "chapter_start": 1, "chapter_end": 3, "current_chapter": 3,
        "timing_summary": {"target_chapters": [1, 3]}}
    other = state.service_class()
    results = await asyncio.gather(state.service.resume("retry-job"),
        other.resume("retry-job"), return_exceptions=True)
    assert sum(isinstance(result, ValueError) for result in results) == 1
    assert len(state.queued) == 1


async def test_prescan_failure_releases_registered_job_before_dispatch(retry_harness):
    state = retry_harness
    async def fail_prescan(_novel_id):
        raise RuntimeError("预扫描存储读取失败")
    state.service._ensure_prescan = fail_prescan
    with pytest.raises(RuntimeError, match="存储读取失败"):
        await state.service.start("own-book", 1, 3)
    assert state.statuses[-1][1] == "completed_with_errors"
    assert state.service._task_signals == {}
    assert state.queued == []
