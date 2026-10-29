"""云端 LLM 并发闸必须跟随当前事件循环重建（reload/测试换 loop 后不能永久等待）。"""
from __future__ import annotations

import asyncio

from src.infra.openai_client import _get_cloud_semaphore


def test_semaphore_is_recreated_for_a_new_event_loop():
    async def grab() -> asyncio.Semaphore:
        return _get_cloud_semaphore()

    first = asyncio.run(grab())
    second = asyncio.run(grab())
    assert first is not second
