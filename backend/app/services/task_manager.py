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

from app.core.config import settings
from app.core.constants import SINGLE_USER_ID
from app.core.logging import get_logger

logger = get_logger("services.task_manager")

TASKS_DIR = settings.tasks_local_root

# 任务文件 GC 参数
GC_MAX_FILES = 200          # 文件总数上限
GC_STALE_DAYS = 7           # 完成/失败任务超过该天数删除

# PROCESSING 任务超过该秒数无更新（如服务重启中断执行）→ 自动标记失败。
# 大任务（整部作品灌入）可能单章耗时较长，但进度会持续更新；
# 2 小时完全无进展基本可判定执行已死。
STALE_TIMEOUT = 2 * 60 * 60  # 2 小时

# 启动回收用的固定说明（与 generation_jobs 同一口径的措辞）
RECOVER_ERROR = "服务重启，任务已中断，请重新提交"
STALE_ERROR = "任务超时（可能因服务重启中断），请重新提交"


def is_stale(status: TaskStatus | str, updated_at: float, *, now: float | None = None) -> bool:
    """非终态且超过 STALE_TIMEOUT 无更新 → 执行已死。

    PENDING 也算：那是 create_task 到协程开跑之间的窗口，正常只有秒级；
    卡了 2 小时的 PENDING 说明登记完进程就没了。此前只判 PROCESSING，
    于是 4 个 pending 僵尸永久留在列表里（现网实测最老 109 天：_gc_tasks
    不删非终态文件，等于既不回收也不清理）。
    """
    value = status.value if isinstance(status, TaskStatus) else str(status)
    if value not in (TaskStatus.PENDING.value, TaskStatus.PROCESSING.value):
        return False
    return (now if now is not None else time.time()) - updated_at > STALE_TIMEOUT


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
        # 顺手做 GC：清理过期/超量的完成、失败任务文件（绝不删运行中/处理中）
        self._gc_tasks()
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        task = AsyncTask(
            task_id=task_id,
            task_type=task_type,
            metadata=metadata or {},
            user_id=user_id,
        )
        self._save(task)
        return task_id

    def _gc_tasks(self) -> None:
        """模块级 GC：清理过期/超量的完成、失败任务文件。

        - 完成/失败状态且超过 7 天（updated_at）未更新的文件删除；
        - 文件总数超过 200 时按最旧优先删到 200 以内（仍只删完成/失败）；
        - 运行中/处理中任务绝对不删；
        - 任何异常仅 warning，不影响主流程。
        """
        try:
            now = time.time()
            expire = GC_STALE_DAYS * 24 * 3600
            # 第一遍：删除超过 7 天的完成/失败文件
            for path in TASKS_DIR.glob("*.json"):
                try:
                    data = json.loads(path.read_text("utf-8"))
                except Exception:
                    continue
                status = data.get("status")
                if status not in (TaskStatus.COMPLETED.value, TaskStatus.FAILED.value):
                    continue  # 运行中/处理中绝不删
                finished = data.get("updated_at") or data.get("created_at") or 0.0
                if now - finished > expire:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            # 第二遍：总数超 200 → 删最旧的完成/失败文件。
            # 预留 1 个名额给本函数之后即将写入的新任务文件（create_task 在 GC 后_save），
            # 否则新文件落盘后总数会恒为 201，无法真正压到 200 以内。
            remaining = list(TASKS_DIR.glob("*.json"))
            excess = len(remaining) - (GC_MAX_FILES - 1)
            if excess <= 0:
                return
            candidates: list[tuple[float, Path]] = []
            for path in remaining:
                try:
                    data = json.loads(path.read_text("utf-8"))
                except Exception:
                    continue
                status = data.get("status")
                if status not in (TaskStatus.COMPLETED.value, TaskStatus.FAILED.value):
                    continue
                finished = data.get("updated_at") or data.get("created_at") or 0.0
                candidates.append((finished, path))
            candidates.sort(key=lambda x: x[0])  # 最旧优先
            for _, path in candidates[:excess]:
                try:
                    path.unlink()
                except OSError:
                    pass
        except Exception as exc:
            logger.warning("task GC failed: %s", exc)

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
        # 超时保护：非终态任务超过 STALE_TIMEOUT 无进展（如后端重启中断了
        # 执行中的任务），标记为失败，避免前端永远显示"进行中"。
        if is_stale(task.status, task.updated_at):
            task.status = TaskStatus.FAILED
            task.error = STALE_ERROR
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
        # 已取消/失败的任务不被迟到的成功回调覆盖（协程可能在取消前已跑到 complete）
        if task.status == TaskStatus.FAILED:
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

    def cancel_task(self, task_id: str, reason: str = "用户取消") -> AsyncTask | None:
        """把 pending/processing 任务标记为失败（取消）。

        注意：这里只改状态记录；正在运行的协程终止由调用方配合
        app.core.background.cancel_by_name 尽力而为地 cancel——即便协程没停，
        complete_task 也不会覆盖已取消状态，结果会被丢弃。
        """
        task = self.get_task(task_id)
        if not task:
            return None
        if task.status not in (TaskStatus.PENDING, TaskStatus.PROCESSING):
            return task
        task.status = TaskStatus.FAILED
        task.error = reason
        task.updated_at = time.time()
        self._save(task)
        return task

    def spawn_name(self, task: AsyncTask) -> str:
        """推测该任务的 spawn 协程名（与各业务 spawn(name=...) 约定保持同步）。

        - market_dissect_{task_id} / market_candidates_{task_id} / batch_write_{task_id}：名字含 task_id；
        - story_bootstrap：story-bootstrap-{story_id}（从 metadata 取）。
        匹配不上返回空串（调用方跳过协程取消，仅标记状态）。
        """
        tt = task.task_type
        if tt in ("market_dissect", "market_candidates", "batch_write"):
            return f"{tt}_{task.task_id}"
        if tt == "story_bootstrap":
            story_id = (task.metadata or {}).get("story_id")
            return f"story-bootstrap-{story_id}" if story_id else ""
        return ""

    def list_tasks(
        self,
        task_type: str = "",
        limit: int = 50,
        user_id: str | None = None,
    ) -> list[AsyncTask]:
        tasks: list[AsyncTask] = []
        now = time.time()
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
                # 超时保护（与 get_task 同一判定）：任务面板拉的是本接口，
                # 原先只有 get_task 做超时转换，于是「进行中」的僵尸任务在面板里
                # 无限期挂着——现网 35 个任务文件里 16 个是死的，最老 109 天。
                # 这里只改这份返回值、不回写文件：本接口被前端轮询，读路径不该写盘
                # （回写交给启动回收，一次性收敛）。
                if is_stale(task.status, task.updated_at, now=now):
                    task.status = TaskStatus.FAILED
                    task.error = STALE_ERROR
                tasks.append(task)
            except Exception:
                continue
        # 按创建时间倒序（M33：原来按文件名随机 UUID 排序，limit 会截掉最近任务）
        tasks.sort(key=lambda t: t.created_at, reverse=True)
        return tasks[:limit]

    def recover_stale_tasks(self) -> int:
        """启动回收：把任何非终态任务改判失败，返回条数。

        依据（与 analyzer 的 recover_stale_tasks 同一条）：任务协程活在进程内的
        asyncio loop 里，新进程里没有任何一个还活着。所以这里不需要 STALE_TIMEOUT
        那么长的观察窗口——刚被 kill 的任务也已经是死的。

        幂等：条件筛选后逐个回写，重复启动不产生新副作用。不改结果数据，
        只改状态字段，作者的创作内容不受影响（重提时各步骤会跳过已完成部分）。
        """
        recovered = 0
        with self._lock:
            for path in TASKS_DIR.glob("*.json"):
                task = self._read_task_raw(path.stem)
                if task is None:
                    continue
                if task.status not in (TaskStatus.PENDING, TaskStatus.PROCESSING):
                    continue
                task.status = TaskStatus.FAILED
                task.error = RECOVER_ERROR
                task.updated_at = time.time()
                self._save(task)
                recovered += 1
        if recovered:
            logger.warning("启动回收中断任务 %s 条（进程重启，协程已不存在）", recovered)
        return recovered

    def _save(self, task: AsyncTask) -> None:
        with self._lock:
            path = self._task_path(task.task_id)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(task.to_dict(), ensure_ascii=False, indent=2), "utf-8"
            )
            os.replace(tmp, path)  # 原子替换（M32）：避免崩溃时任务文件半截损坏
