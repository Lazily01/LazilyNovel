"""Stopping a task from a sync FastAPI route must cross the loop boundary safely."""
import asyncio

import pytest

from app.core.background import cancel_by_name, spawn


@pytest.mark.asyncio
async def test_cancel_by_name_from_worker_thread():
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def sleeper():
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    task = spawn(sleeper(), name="cross-thread-cancel-test")
    await asyncio.wait_for(started.wait(), timeout=2)
    assert await asyncio.to_thread(cancel_by_name, "cross-thread-cancel-test") == 1
    await asyncio.wait_for(cancelled.wait(), timeout=2)
    await asyncio.gather(task, return_exceptions=True)
