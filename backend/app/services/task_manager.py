"""
异步任务管理器（借鉴 MiroFish TaskManager）。

提供持久化的任务状态追踪，支持进度百分比和分阶段详情。
图谱构建、报告生成等耗时操作都通过 TaskManager 追踪进度。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from threading import RLock

from app.core.config import BACKEND_DIR
from app.core.constants import SINGLE_USER_ID

TASKS_DIR = BACKEND_DIR / ".tasks"

# PROCESSING 任务超过该秒数无更新（如服务重启中断执行）→ 自动标记失败。
# 大任务（整部作品灌入）可能单章耗时较长，但进度会持续更新；
# 2 小时完全无进展基本可判定执行已死。
STALE_TIMEOUT = 2 * 60 * 60  # 2 小时


class TaskStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class AsyncTask:
    """异步任务。"""
    task_id: str
    task_type: str = ""
    status: TaskStatus = TaskStatus.PENDING
    progress: int = 0          # 0-100
    message: str = ""
    result: dict | None = None
    error: str | None = None
    user_id: str = str(SINGLE_USER_ID)  # 归属用户（单用户模式默认，多用户化时由路由注入）
    progress_detail: dict | None = None  # 分阶段详情
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "task_type": self.task_type,
            "status": self.status.value if isinstance(self.status, TaskStatus) else self.status,
            "progress": self.progress,
            "message": self.message,
            "result": self.result,
            "error": self.error,
            "user_id": self.user_id,
            "progress_detail": self.progress_detail,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": self.metadata,
        }


class TaskManager:
    """文件持久化的任务管理器（线程安全）。"""

    _lock = RLock()

    def __init__(self) -> None:
        TASKS_DIR.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _task_path(task_id: str) -> Path:
        return TASKS_DIR / f"{task_id}.json"

    def create_task(
        self,
        task_type: str = "",
        metadata: dict | None = None,
        user_id: str = str(SINGLE_USER_ID),
    ) -> str:
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        task = AsyncTask(
            task_id=task_id,
            task_type=task_type,
            metadata=metadata or {},
            user_id=user_id,
        )
        self._save(task)
        return task_id

    def create_task_if_not_running(
        self,
        task_type: str,
        story_id: int,
        metadata: dict | None = None,
        user_id: str = str(SINGLE_USER_ID),
    ) -> str | None:
        """原子创建任务：若同 story 已有活跃的同类型任务则不创建。

        防双跑：检查与创建在同一个锁内完成，避免两个请求同时通过检查
        （list_tasks 与 create_task 分离时有竞态窗口，多 worker 下会双跑）。
        返回新任务 id；已有进行中任务时返回 None。

        活跃 = PENDING 或 PROCESSING 且未超时（H17：PENDING 窗口也要防；
        M9：worker 崩溃后 stale 任务不阻塞新提交）。
        """
        with self._lock:
            now = time.time()
            for path in TASKS_DIR.glob("*.json"):
                try:
                    data = json.loads(path.read_text("utf-8"))
                except Exception:
                    continue
                status = data.get("status")
                is_active = status in (TaskStatus.PROCESSING.value, TaskStatus.PENDING.value)
                # 超时无更新的任务视为已死（worker 崩溃），不阻塞新任务
                is_stale = now - data.get("updated_at", 0) > STALE_TIMEOUT
                if (
                    data.get("task_type") == task_type
                    and (data.get("metadata") or {}).get("story_id") == story_id
                    and is_active
                    and not is_stale
                ):
                    return None
            return self.create_task(
                task_type=task_type,
                metadata=metadata or {"story_id": story_id},
                user_id=user_id,
            )

    def _read_task_raw(self, task_id: str) -> AsyncTask | None:
        """读取任务原始状态，不做 stale 副作用。

        供 update_task 等使用：避免 get_task 先把 stale 任务标 FAILED、
        随后又被 update 覆盖回 PROCESSING 而复活已死任务（M30）。
        """
        path = self._task_path(task_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text("utf-8"))
            return AsyncTask(
                task_id=data["task_id"],
                task_type=data.get("task_type", ""),
                status=TaskStatus(data.get("status", "pending")),
                progress=data.get("progress", 0),
                message=data.get("message", ""),
                result=data.get("result"),
                error=data.get("error"),
                user_id=data.get("user_id", str(SINGLE_USER_ID)),
                progress_detail=data.get("progress_detail"),
                created_at=data.get("created_at", time.time()),
                updated_at=data.get("updated_at", time.time()),
                metadata=data.get("metadata", {}),
            )
        except Exception:
            return None

    def get_task(self, task_id: str) -> AsyncTask | None:
        task = self._read_task_raw(task_id)
        if task is None:
            return None
        # 超时保护：PROCESSING 任务超过 STALE_TIMEOUT 无进展（如后端重启
        # 中断了执行中的任务），标记为失败，避免前端永远显示"进行中"。
        if task.status == TaskStatus.PROCESSING and time.time() - task.updated_at > STALE_TIMEOUT:
            task.status = TaskStatus.FAILED
            task.error = "任务超时（可能因服务重启中断），请重新提交"
            task.updated_at = time.time()
            self._save(task)
        return task

    def update_task(
        self,
        task_id: str,
        *,
        status: TaskStatus | None = None,
        progress: int | None = None,
        message: str | None = None,
        progress_detail: dict | None = None,
    ) -> None:
        task = self._read_task_raw(task_id)
        if not task:
            return
        # 不复活已失败的任务（M30）：stale 或显式失败的 task 不应被 update 回 PROCESSING
        if task.status == TaskStatus.FAILED and status == TaskStatus.PROCESSING:
            return
        if status is not None:
            task.status = status
        if progress is not None:
            task.progress = progress
        if message is not None:
            task.message = message
        if progress_detail is not None:
            task.progress_detail = progress_detail
        task.updated_at = time.time()
        self._save(task)

    def complete_task(self, task_id: str, result: dict | None = None) -> None:
        task = self.get_task(task_id)
        if not task:
            return
        task.status = TaskStatus.COMPLETED
        task.progress = 100
        task.result = result
        task.updated_at = time.time()
        self._save(task)

    def fail_task(self, task_id: str, error: str) -> None:
        task = self.get_task(task_id)
        if not task:
            return
        task.status = TaskStatus.FAILED
        task.error = error
        task.updated_at = time.time()
        self._save(task)

    def list_tasks(
        self,
        task_type: str = "",
        limit: int = 50,
        user_id: str | None = None,
    ) -> list[AsyncTask]:
        tasks: list[AsyncTask] = []
        for path in TASKS_DIR.glob("*.json"):
            try:
                data = json.loads(path.read_text("utf-8"))
                task = AsyncTask(
                    task_id=data["task_id"],
                    task_type=data.get("task_type", ""),
                    status=TaskStatus(data.get("status", "pending")),
                    progress=data.get("progress", 0),
                    message=data.get("message", ""),
                    result=data.get("result"),
                    error=data.get("error"),
                    user_id=data.get("user_id", str(SINGLE_USER_ID)),
                    progress_detail=data.get("progress_detail"),
                    created_at=data.get("created_at", 0),
                    updated_at=data.get("updated_at", 0),
                    metadata=data.get("metadata", {}),
                )
                if task_type and task.task_type != task_type:
                    continue
                if user_id is not None and task.user_id != user_id:
                    continue
                tasks.append(task)
            except Exception:
                continue
        # 按创建时间倒序（M33：原来按文件名随机 UUID 排序，limit 会截掉最近任务）
        tasks.sort(key=lambda t: t.created_at, reverse=True)
        return tasks[:limit]

    def _save(self, task: AsyncTask) -> None:
        with self._lock:
            path = self._task_path(task.task_id)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(task.to_dict(), ensure_ascii=False, indent=2), "utf-8"
            )
            os.replace(tmp, path)  # 原子替换（M32）：避免崩溃时任务文件半截损坏
