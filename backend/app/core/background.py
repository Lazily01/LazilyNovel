"""后台任务派生：统一持强引用 + 异常日志 + 线程安全。

CPython 事件循环对 Task 只持弱引用——裸 `asyncio.create_task` 的返回值若不保存，
任务可能在 await 间隙被 GC 中途回收（官方文档明确要求保存引用），且未观察的
异常会被静默吞掉。所有 fire-and-forget 派生统一走 `spawn`；需要取消/等待的
任务仍应自己持有返回的 Task。

线程安全：主应用路由里 sync def 与 async def 并存——sync 路由跑在 Starlette
线程池，线程内没有事件循环。spawn 在无循环线程里通过
run_coroutine_threadsafe 把任务跨线程提交到主循环（lifespan 里 register_main_loop
登记），两条路径行为一致。
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Coroutine
from typing import Any

from app.core.logging import get_logger

logger = get_logger("core.background")

_tasks: set[asyncio.Task] = set()
_main_loop: asyncio.AbstractEventLoop | None = None
_loop_lock = threading.Lock()


def register_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    """登记主事件循环（FastAPI lifespan 里调用一次）。"""
    global _main_loop
    with _loop_lock:
        _main_loop = loop


def _get_main_loop() -> asyncio.AbstractEventLoop:
    with _loop_lock:
        loop = _main_loop
    if loop is None or loop.is_closed():
        raise RuntimeError("主事件循环未注册，无法派生后台任务")
    return loop


async def _logged(coro: Coroutine[Any, Any, Any], name: str | None) -> None:
    """包装协程：未捕获异常记录日志（跨线程路径没有 Task 回调可挂）。"""
    try:
        await coro
    except Exception as exc:  # noqa: BLE001 后台任务异常只记日志
        logger.error("后台任务 %s 异常退出: %r", name or coro.__qualname__, exc, exc_info=exc)


def spawn(coro: Coroutine[Any, Any, Any], *, name: str | None = None) -> Any:
    """派生后台任务。事件循环线程内返回 asyncio.Task，
    线程池线程内返回 concurrent.futures.Future（同样已注册异常日志）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # sync 路由（线程池线程）：跨线程提交到主事件循环
        loop = _get_main_loop()
        wrapped = _logged(coro, name)
        try:
            return asyncio.run_coroutine_threadsafe(wrapped, loop)
        except Exception:
            wrapped.close()
            raise

    task = asyncio.create_task(_logged(coro, name), name=name)
    _tasks.add(task)
    task.add_done_callback(_reap)
    return task


def _reap(task: asyncio.Task) -> None:
    _tasks.discard(task)


def cancel_by_name(name: str) -> int:
    """按协程名取消运行中的后台任务（尽力而为）。

    sync 路由在线程池里执行；跨线程须把 cancel 调度回任务所属事件循环。
    run_coroutine_threadsafe 返回的 Future 不在 _tasks 内，仍由任务心跳
    观察 stop_requested 兜底。返回已发出取消请求的数量。
    """
    if not name:
        return 0
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None
    hit = 0
    for t in list(_tasks):
        try:
            if t.get_name() == name and not t.done():
                if t.get_loop() is current_loop:
                    if t.cancel():
                        hit += 1
                else:
                    t.get_loop().call_soon_threadsafe(t.cancel)
                    hit += 1
        except RuntimeError:
            # 事件循环已随任务关闭等边缘情况，跳过
            continue
    return hit


async def drain_background_tasks(timeout: float = 5.0) -> None:
    """Wait briefly for local background tasks, then cancel leftovers cleanly.

    This is used by application shutdown and async tests.  Letting the event
    loop close with live tasks can abandon database cancellation coroutines and
    also lose a just-finished conversation's summary.
    """
    current = asyncio.current_task()
    tasks = [task for task in list(_tasks) if task is not current and not task.done()]
    if not tasks:
        return

    _done, pending = await asyncio.wait(tasks, timeout=timeout)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
