"""后台任务派生：统一持强引用 + 异常日志。

CPython 事件循环对 Task 只持弱引用——裸 `asyncio.create_task` 的返回值若不保存，
任务可能在 await 间隙被 GC 中途回收（官方文档明确要求保存引用），且未观察的
异常会被静默吞掉。所有 fire-and-forget 派生统一走 `spawn`；需要取消/等待的
任务仍应自己持有返回的 Task。
"""
from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

from app.core.logging import get_logger

logger = get_logger("core.background")

_tasks: set[asyncio.Task] = set()


def spawn(coro: Coroutine[Any, Any, Any], *, name: str | None = None) -> asyncio.Task:
    """派生后台任务：持强引用防 GC 回收，结束时记录未捕获异常。"""
    task = asyncio.create_task(coro, name=name)
    _tasks.add(task)
    task.add_done_callback(_reap)
    return task


def _reap(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("后台任务 %s 异常退出: %r", task.get_name(), exc, exc_info=exc)
