"""TaskManager 超时保护测试：PROCESSING 任务超过 STALE_TIMEOUT 无更新自动标记失败。"""
from __future__ import annotations

import time

from app.services.task_manager import TaskManager, TaskStatus


def test_stale_processing_task_marked_failed(tmp_path, monkeypatch):
    """超过超时时间无更新的 PROCESSING 任务 → 自动 FAILED。"""
    import app.services.task_manager as tm_mod

    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "STALE_TIMEOUT", 60)  # 缩短超时便于测试

    tm = TaskManager()
    task_id = tm.create_task(task_type="build_graph")
    # 直接伪造一个很久没更新的 PROCESSING 任务
    stale = tm.get_task(task_id)
    stale.status = TaskStatus.PROCESSING
    stale.updated_at = time.time() - 120  # 120 秒前（>60s 超时）
    tm._save(stale)

    fetched = tm.get_task(task_id)
    assert fetched is not None
    assert fetched.status == TaskStatus.FAILED
    assert "超时" in (fetched.error or "")


def test_fresh_processing_task_not_touched(tmp_path, monkeypatch):
    """还在正常更新的 PROCESSING 任务不受影响。"""
    import app.services.task_manager as tm_mod

    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "STALE_TIMEOUT", 60)

    tm = TaskManager()
    task_id = tm.create_task(task_type="build_graph")
    stale = tm.get_task(task_id)
    stale.status = TaskStatus.PROCESSING
    stale.updated_at = time.time() - 10  # 10 秒前（未超时）
    tm._save(stale)

    fetched = tm.get_task(task_id)
    assert fetched is not None
    assert fetched.status == TaskStatus.PROCESSING


def test_completed_task_never_marked(tmp_path, monkeypatch):
    """已完成的旧任务不因超时逻辑被误改。"""
    import app.services.task_manager as tm_mod

    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "STALE_TIMEOUT", 60)

    tm = TaskManager()
    task_id = tm.create_task(task_type="build_graph")
    tm.complete_task(task_id, {"ok": True})

    fetched = tm.get_task(task_id)
    assert fetched is not None
    assert fetched.status == TaskStatus.COMPLETED
