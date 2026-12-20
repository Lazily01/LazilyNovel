"""TaskManager 取消能力测试（2026-09-04 真实链路验证轮新增）。

覆盖：
- cancel_task：pending/processing → failed；已结束任务拒绝取消
- complete_task：已取消（FAILED）任务不被迟到的成功回调覆盖
- spawn_name：与各业务 spawn(name=...) 的命名约定保持同步
"""
from __future__ import annotations

import app.services.task_manager as tm_mod
from app.services.task_manager import TaskManager, TaskStatus


def _make_tm(tmp_path, monkeypatch) -> TaskManager:
    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    return TaskManager()


def test_cancel_pending_task(tmp_path, monkeypatch):
    tm = _make_tm(tmp_path, monkeypatch)
    task_id = tm.create_task(task_type="market_dissect")
    task = tm.cancel_task(task_id, reason="已取消")
    assert task is not None
    assert task.status == TaskStatus.FAILED
    assert task.error == "已取消"
    assert tm.get_task(task_id).status == TaskStatus.FAILED


def test_cancel_processing_task(tmp_path, monkeypatch):
    tm = _make_tm(tmp_path, monkeypatch)
    task_id = tm.create_task(task_type="story_bootstrap")
    tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=10)
    tm.cancel_task(task_id)
    assert tm.get_task(task_id).status == TaskStatus.FAILED


def test_cancel_rejects_finished_task(tmp_path, monkeypatch):
    tm = _make_tm(tmp_path, monkeypatch)
    task_id = tm.create_task(task_type="market_candidates")
    tm.complete_task(task_id, {"ok": True})
    task = tm.cancel_task(task_id)
    assert task is not None
    assert task.status == TaskStatus.COMPLETED  # 未被改成 FAILED


def test_complete_does_not_override_cancelled(tmp_path, monkeypatch):
    """取消后协程若仍跑到 complete_task，结果必须被丢弃（不覆盖 FAILED）。"""
    tm = _make_tm(tmp_path, monkeypatch)
    task_id = tm.create_task(task_type="market_dissect")
    tm.cancel_task(task_id, reason="已取消")
    tm.complete_task(task_id, {"late": True})
    task = tm.get_task(task_id)
    assert task.status == TaskStatus.FAILED
    assert task.error == "已取消"
    assert task.result is None


def test_spawn_name_conventions(tmp_path, monkeypatch):
    tm = _make_tm(tmp_path, monkeypatch)

    tid = tm.create_task(task_type="market_dissect")
    assert tm.spawn_name(tm.get_task(tid)) == f"market_dissect_{tid}"

    tid = tm.create_task(task_type="market_candidates")
    assert tm.spawn_name(tm.get_task(tid)) == f"market_candidates_{tid}"

    tid = tm.create_task(
        task_type="story_bootstrap", metadata={"story_id": 94}
    )
    assert tm.spawn_name(tm.get_task(tid)) == "story-bootstrap-94"

    tid = tm.create_task(task_type="story_bootstrap")  # 无 story_id：只标记状态，不猜名
    assert tm.spawn_name(tm.get_task(tid)) == ""

    tid = tm.create_task(task_type="unknown_type")
    assert tm.spawn_name(tm.get_task(tid)) == ""
