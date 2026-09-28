"""SSE 响应辅助。"""
from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterable

from sse_starlette.sse import EventSourceResponse

from app.core.logging import get_logger
from app.exceptions import AppError

logger = get_logger("routers._sse")


def sse_event(event: str, data: dict | str) -> dict:
    if isinstance(data, str):
        return {"event": event, "data": data}
    return {"event": event, "data": json.dumps(data, ensure_ascii=False)}


async def safe_sse(gen: AsyncIterable[dict]) -> AsyncGenerator[dict, None]:
    """包裹生成器，把异常转成 error 事件而不是 500。"""
    try:
        async for ev in gen:
            yield ev
    except AppError as exc:
        yield sse_event("error", {"error": exc.message, "code": exc.code})
    except Exception as exc:
        logger.exception("SSE handler crashed")
        yield sse_event("error", {"error": f"{type(exc).__name__}: {exc}"})
    finally:
        # EventSourceResponse 关闭外层流时，async for 不会自动关闭内层生成器。
        # 显式传播 aclose，才能释放模型任务并记录本轮中断状态。
        close = getattr(gen, "aclose", None)
        if close is not None:
            await close()


def sse_response(gen: AsyncIterable[dict], *, ping: int | None = None) -> EventSourceResponse:
    return EventSourceResponse(safe_sse(gen), ping=ping or 15)
