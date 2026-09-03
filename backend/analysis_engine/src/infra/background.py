"""后台任务派生：统一持强引用 + 异常日志。

裸 `asyncio.create_task` 的返回值若不保存，事件循环只持弱引用，任务可能在
await 间隙被 GC 中途回收，且未观察的异常会被静默吞掉。fire-and-forget 派生
统一走 `spawn`；需要取消/等待的任务仍应自己持有返回的 Task。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger(__name__)

_tasks: set[asyncio.Task] = set()


def spawn(coro: Coroutine[Any, Any, Any], *, name: str | None = None) -> asyncio.Task:
    """Spawn a background task: keep a strong reference (GC safety) and log
    any uncaught exception on completion."""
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
        logger.error("Background task %s failed: %r", task.get_name(), exc, exc_info=exc)
