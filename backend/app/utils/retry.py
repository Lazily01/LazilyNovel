"""
API 调用重试机制。从 MiroFish 移植，适配 LazilyNovel 异步架构。

提供装饰器 + 类方法两种使用方式，支持指数退避 + 随机抖动。
"""
from __future__ import annotations

import asyncio
import functools
import logging
import random
from typing import Any, Callable, Optional, Type

logger = logging.getLogger(__name__)


def retry_with_backoff(
    max_retries: int = 3,
    initial_delay: float = 1.0,
    max_delay: float = 30.0,
    backoff_factor: float = 2.0,
    jitter: bool = True,
    exceptions: tuple[Type[Exception], ...] = (Exception,),
):
    """异步重试装饰器，带指数退避 + 随机抖动。

    用法:
        @retry_with_backoff(max_retries=3, exceptions=(UpstreamError,))
        async def call_llm():
            ...
    """

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exception: Optional[Exception] = None
            delay = initial_delay

            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == max_retries:
                        logger.error("函数 %s 在 %d 次重试后仍失败: %s", func.__name__, max_retries, e)
                        raise

                    current_delay = min(delay, max_delay)
                    if jitter:
                        current_delay *= 0.5 + random.random()

                    logger.warning(
                        "函数 %s 第 %d/%d 次重试，%.1fs 后重试: %s",
                        func.__name__, attempt + 1, max_retries, current_delay, e,
                    )
                    await asyncio.sleep(current_delay)
                    delay *= backoff_factor

            raise last_exception  # type: ignore[misc]

        return wrapper

    return decorator


async def call_with_retry(
    coro_factory: Callable[[], Any],
    *,
    max_retries: int = 3,
    initial_delay: float = 1.0,
    max_delay: float = 30.0,
    backoff_factor: float = 2.0,
    jitter: bool = True,
    exceptions: tuple[Type[Exception], ...] = (Exception,),
    on_retry: Optional[Callable[[Exception, int], Any]] = None,
) -> Any:
    """调用 async 函数并在失败时重试。适用场景：无法用装饰器的情况。

    Args:
        coro_factory: 返回可等待对象的工厂函数（每次重试都重新调用）
        on_retry: 重试时的回调 (exception, attempt_number)
    """
    last_exception: Optional[Exception] = None
    delay = initial_delay

    for attempt in range(max_retries + 1):
        try:
            return await coro_factory()
        except exceptions as e:
            last_exception = e
            if attempt == max_retries:
                logger.error("调用在 %d 次重试后仍失败: %s", max_retries, e)
                raise

            current_delay = min(delay, max_delay)
            if jitter:
                current_delay *= 0.5 + random.random()

            logger.warning("调用第 %d/%d 次重试，%.1fs 后重试: %s", attempt + 1, max_retries, current_delay, e)

            if on_retry:
                on_retry(e, attempt + 1)

            await asyncio.sleep(current_delay)
            delay *= backoff_factor

    raise last_exception  # type: ignore[misc]
