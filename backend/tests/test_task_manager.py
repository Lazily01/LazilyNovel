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


def test_pending_task_blocks_new_creation(tmp_path, monkeypatch):
    """H17：PENDING 状态的任务也应阻塞同 story 的新任务（防 PENDING 窗口双跑）。"""
    import app.services.task_manager as tm_mod

    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "STALE_TIMEOUT", 60)

    tm = TaskManager()
    tm.create_task(task_type="build_graph", metadata={"story_id": 1})
    # 新建任务默认 PENDING，应阻塞第二次创建
    second = tm.create_task_if_not_running("build_graph", 1)
    assert second is None, "PENDING 任务应阻塞新任务创建（H17）"


def test_stale_processing_does_not_block(tmp_path, monkeypatch):
    """M9：stale 的 PROCESSING 任务（worker 崩溃）不应阻塞新任务提交。"""
    import app.services.task_manager as tm_mod

    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "STALE_TIMEOUT", 60)

    tm = TaskManager()
    task_id = tm.create_task(task_type="build_graph", metadata={"story_id": 1})
    stale = tm._read_task_raw(task_id)
    stale.status = TaskStatus.PROCESSING
    stale.updated_at = time.time() - 120  # 超过 60s 超时
    tm._save(stale)

    second = tm.create_task_if_not_running("build_graph", 1)
    assert second is not None, "stale 任务不应阻塞新任务（M9）"


def test_update_task_does_not_revive_failed(tmp_path, monkeypatch):
    """M30：update_task 不应把已 FAILED 的任务复活为 PROCESSING。"""
    import app.services.task_manager as tm_mod

    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "STALE_TIMEOUT", 60)

    tm = TaskManager()
    task_id = tm.create_task(task_type="build_graph", metadata={"story_id": 1})
    tm.fail_task(task_id, "boom")
    tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=50)

    fetched = tm.get_task(task_id)
    assert fetched is not None
    assert fetched.status == TaskStatus.FAILED, "FAILED 任务不应被 update 复活为 PROCESSING（M30）"


def test_list_tasks_sorted_by_created_desc(tmp_path, monkeypatch):
    """M33：list_tasks 按创建时间倒序，最近任务排前面（非文件名随机序）。"""
    import app.services.task_manager as tm_mod

    monkeypatch.setattr(tm_mod, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "STALE_TIMEOUT", 600)

    tm = TaskManager()
    tm.create_task(task_type="build_graph", metadata={"story_id": 1})
    time.sleep(0.01)
    id_b = tm.create_task(task_type="build_graph", metadata={"story_id": 2})
    time.sleep(0.01)
    id_c = tm.create_task(task_type="build_graph", metadata={"story_id": 3})

    tasks = tm.list_tasks(limit=2)
    assert [t.task_id for t in tasks] == [id_c, id_b], "应按创建时间倒序（M33）"
