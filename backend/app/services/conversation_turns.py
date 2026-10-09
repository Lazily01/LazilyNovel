"""Run an existing conversation SSE generator as a server-owned, persisted turn.

The browser observes a snapshot; disconnecting does not own or cancel the model.
This is an in-process worker with DB state, not a distributed queue: a process
restart marks an unfinished turn interrupted and never silently replays a write.
"""
from __future__ import annotations

import asyncio
import contextvars
import datetime
import json
import time

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.background import cancel_by_name, spawn
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.exceptions import Conflict, NotFound
from app.models.conversation_turn import ConversationTurn

logger = get_logger("services.conversation_turns")

ACTIVE = ("pending", "running")
TERMINAL = ("succeeded", "failed", "cancelled", "interrupted")
STALE_SECONDS = 30
FLUSH_SECONDS = 0.5
HEARTBEAT_SECONDS = 5
current_turn_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "current_conversation_turn_id", default=None,
)


def _utc_naive_now() -> datetime.datetime:
    """Match PostgreSQL's UTC-valued timestamp-without-time-zone defaults."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def turn_out(turn: ConversationTurn) -> dict:
    try:
        tool_events = json.loads(turn.tool_events or "[]")
    except ValueError:
        tool_events = []
    return {
        "id": turn.id,
        "conversation_id": turn.conversation_id,
        "request_id": turn.request_id,
        "content": turn.content,
        "status": turn.status,
        "stop_requested": turn.stop_requested,
        "reply": turn.reply,
        "chapter_preview": turn.chapter_preview,
        "tool_events": tool_events,
        "suggest_save": turn.suggest_save,
        "error": turn.error,
        "created_at": turn.created_at.isoformat(),
        "updated_at": turn.updated_at.isoformat(),
    }


def get_owned_turn(turn_id: int, user_id: int) -> ConversationTurn:
    with SessionLocal() as db:
        turn = db.query(ConversationTurn).filter_by(id=turn_id, user_id=user_id).first()
        if turn is None:
            raise NotFound("对话任务不存在")
        db.expunge(turn)
        return turn


def latest_turn(conversation_id: int, user_id: int) -> ConversationTurn | None:
    with SessionLocal() as db:
        turn = (
            db.query(ConversationTurn)
            .filter_by(conversation_id=conversation_id, user_id=user_id)
            .order_by(ConversationTurn.id.desc())
            .first()
        )
        if turn is not None:
            db.expunge(turn)
        return turn


def create_turn(
    *, conversation_id: int, user_id: int, request_id: str,
    content: str, quote: str | None, chapter_context: str | None, endpoint_id: int | None = None,
    chapter_number: int | None = None,
) -> tuple[ConversationTurn, bool]:
    """One accepted request ID starts at most one worker, even across workers."""
    with SessionLocal() as db:
        existing = db.query(ConversationTurn).filter_by(
            conversation_id=conversation_id, request_id=request_id,
        ).first()
        if existing is not None:
            if (existing.content, existing.quote, existing.chapter_context, existing.endpoint_id, existing.chapter_number) != (content, quote, chapter_context, endpoint_id, chapter_number):
                raise Conflict("相同请求 ID 的内容不一致")
            db.expunge(existing)
            return existing, False

        turn = ConversationTurn(
            conversation_id=conversation_id, user_id=user_id,
            request_id=request_id, content=content, quote=quote,
            chapter_context=chapter_context, endpoint_id=endpoint_id, chapter_number=chapter_number, status="pending",
        )
        db.add(turn)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            duplicate = db.query(ConversationTurn).filter_by(
                conversation_id=conversation_id, request_id=request_id,
            ).first()
            if duplicate is not None:
                if (duplicate.content, duplicate.quote, duplicate.chapter_context, duplicate.endpoint_id, duplicate.chapter_number) != (content, quote, chapter_context, endpoint_id, chapter_number):
                    raise Conflict("相同请求 ID 的内容不一致") from exc
                db.expunge(duplicate)
                return duplicate, False
            raise Conflict("此对话已有一轮正在生成，请等待或停止后再发送") from exc
        db.refresh(turn)
        db.expunge(turn)
        return turn, True


def launch_turn(turn_id: int) -> None:
    spawn(run_turn(turn_id), name=f"conversation-turn-{turn_id}")


def request_stop(turn_id: int, user_id: int) -> ConversationTurn:
    with SessionLocal() as db:
        turn = db.query(ConversationTurn).filter_by(id=turn_id, user_id=user_id).first()
        if turn is None:
            raise NotFound("对话任务不存在")
        if turn.status in ACTIVE:
            turn.stop_requested = True
            if turn.status == "pending":
                # 任务可能尚未获得第一次调度；此时取消 Task 后协程体不会运行，
                # 必须在请求事务里直接写终态，避免永久 pending。
                turn.status = "cancelled"
            db.commit()
        db.refresh(turn)
        db.expunge(turn)
    cancel_by_name(f"conversation-turn-{turn_id}")
    return turn


def _load_turn(turn_id: int) -> ConversationTurn | None:
    with SessionLocal() as db:
        turn = db.get(ConversationTurn, turn_id)
        if turn is not None:
            db.expunge(turn)
        return turn


def _set_status(turn_id: int, status: str, *, error: str | None = None) -> None:
    with SessionLocal() as db:
        turn = db.get(ConversationTurn, turn_id)
        if turn is None or turn.status in TERMINAL:
            return
        turn.status = status
        turn.error = error[:2000] if error else None
        turn.updated_at = _utc_naive_now()
        db.commit()


def _claim_running(turn_id: int) -> bool:
    """Only one worker may move an un-stopped pending turn into execution."""
    with SessionLocal() as db:
        claimed = db.query(ConversationTurn).filter(
            ConversationTurn.id == turn_id,
            ConversationTurn.status == "pending",
            ConversationTurn.stop_requested.is_(False),
        ).update(
            {ConversationTurn.status: "running", ConversationTurn.updated_at: _utc_naive_now()},
            synchronize_session=False,
        )
        db.commit()
        return claimed == 1


def fence_turn_write(db: Session, turn_id: int | None) -> None:
    """Lock an active turn in the same transaction as its write side effect.

    A conditional UPDATE, rather than a read, also serializes with the reaper
    on SQLite and PostgreSQL. A reaped or stopped worker cannot commit a chapter.
    """
    if turn_id is None:
        return
    claimed = db.query(ConversationTurn).filter(
        ConversationTurn.id == turn_id,
        ConversationTurn.status == "running",
        ConversationTurn.stop_requested.is_(False),
    ).update(
        {ConversationTurn.updated_at: _utc_naive_now()},
        synchronize_session=False,
    )
    if claimed != 1:
        raise RuntimeError("对话任务已停止或中断，未写入章节。")


def _save_snapshot(
    turn_id: int, *, reply: str, chapter_preview: str,
    tool_events: list[dict], suggest_save: bool = False,
) -> None:
    with SessionLocal() as db:
        turn = db.get(ConversationTurn, turn_id)
        if turn is None or turn.status in TERMINAL:
            return
        turn.reply = reply
        turn.chapter_preview = chapter_preview[-120_000:]
        turn.tool_events = json.dumps(tool_events[-50:], ensure_ascii=False)
        turn.suggest_save = suggest_save
        turn.updated_at = _utc_naive_now()
        db.commit()


def _heartbeat(turn_id: int) -> bool:
    """Refresh liveness; return whether another request explicitly asked to stop."""
    with SessionLocal() as db:
        turn = db.get(ConversationTurn, turn_id)
        if turn is None or turn.status in TERMINAL:
            return True
        if turn.stop_requested:
            return True
        turn.updated_at = _utc_naive_now()
        db.commit()
        return False


async def run_turn(turn_id: int) -> None:
    """Consume the existing writing path without tying it to a browser socket."""
    from app.routers.ai_conversations import ChatSendIn, send_message
    from shared.models.user import User

    turn = await asyncio.to_thread(_load_turn, turn_id)
    if turn is None:
        return
    if not await asyncio.to_thread(_claim_running, turn_id):
        return
    turn_context_token = current_turn_id.set(turn_id)
    parent = asyncio.current_task()

    async def watch_stop() -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            if await asyncio.to_thread(_heartbeat, turn_id):
                if parent is not None:
                    parent.cancel()
                return

    watcher = asyncio.create_task(watch_stop(), name=f"conversation-turn-watch-{turn_id}")
    response = None
    reply = ""
    chapter_preview = ""
    tool_events: list[dict] = []
    suggest_save = False
    stream_error: str | None = None
    last_flush = time.monotonic()
    try:
        with SessionLocal() as db:
            user = db.get(User, turn.user_id)
            if user is None:
                raise NotFound("用户不存在")
            response = await send_message(
                turn.conversation_id,
                ChatSendIn(
                    content=turn.content, quote=turn.quote,
                    chapter_context=turn.chapter_context, endpoint_id=turn.endpoint_id,
                    chapter_number=turn.chapter_number,
                ),
                request=None, db=db, user=user,
            )
        async for event in response.body_iterator:
            kind = event.get("event")
            data = event.get("data", "")
            if kind == "delta":
                reply += str(data)
            elif kind == "chapter_delta":
                try:
                    chapter_preview += str(json.loads(data).get("text", ""))
                except (ValueError, TypeError, AttributeError):
                    chapter_preview += str(data)
            elif kind == "tool":
                try:
                    tool = json.loads(data)
                except (ValueError, TypeError):
                    tool = {"message": str(data)}
                if tool.get("name") == "write_chapter" and tool.get("status") == "start":
                    chapter_preview = ""
                draft = tool.get("draft")
                if isinstance(draft, dict) and isinstance(draft.get("text"), str):
                    chapter_preview = draft["text"]
                tool_events.append(tool)
            elif kind == "done":
                try:
                    result = json.loads(data)
                    reply = str(result.get("message") or reply)
                    suggest_save = bool(result.get("suggest_save"))
                except (ValueError, TypeError, AttributeError):
                    reply = str(data) or reply
                await asyncio.to_thread(
                    _save_snapshot, turn_id, reply=reply,
                    chapter_preview=chapter_preview, tool_events=tool_events,
                    suggest_save=suggest_save,
                )
                await asyncio.to_thread(
                    _set_status, turn_id,
                    "failed" if stream_error else "succeeded",
                    error=stream_error,
                )
                return
            elif kind == "error":
                try:
                    details = json.loads(data)
                    error = str(details.get("message") or details.get("error") or data)
                except (ValueError, TypeError, AttributeError):
                    error = str(data)
                stream_error = error
            if kind == "tool" or time.monotonic() - last_flush >= FLUSH_SECONDS:
                await asyncio.to_thread(
                    _save_snapshot, turn_id, reply=reply,
                    chapter_preview=chapter_preview, tool_events=tool_events,
                )
                last_flush = time.monotonic()
        await asyncio.to_thread(
            _save_snapshot, turn_id, reply=reply,
            chapter_preview=chapter_preview, tool_events=tool_events,
        )
        await asyncio.to_thread(
            _set_status, turn_id, "failed" if stream_error else "interrupted",
            error=stream_error or "模型流未正常结束，请查看章节后决定是否重试",
        )
    except asyncio.CancelledError:
        await asyncio.to_thread(
            _save_snapshot, turn_id, reply=reply,
            chapter_preview=chapter_preview, tool_events=tool_events,
        )
        current = await asyncio.to_thread(_load_turn, turn_id)
        status = "cancelled" if current and current.stop_requested else "interrupted"
        await asyncio.to_thread(_set_status, turn_id, status, error="已停止" if status == "cancelled" else "服务中断")
        raise
    except Exception as exc:  # noqa: BLE001 任务状态必须落库，错误不能只留在日志
        logger.exception("对话任务失败 turn=%s", turn_id)
        await asyncio.to_thread(_set_status, turn_id, "failed", error=str(exc))
    finally:
        try:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            if response is not None:
                close = getattr(response.body_iterator, "aclose", None)
                if close is not None:
                    await close()
        finally:
            current_turn_id.reset(turn_context_token)


def reap_stale_turns(*, older_than_seconds: int = STALE_SECONDS) -> int:
    """Never replay unfinished writes on restart; mark only stale heartbeats."""
    cutoff = _utc_naive_now() - datetime.timedelta(seconds=older_than_seconds)
    with SessionLocal() as db:
        count = db.query(ConversationTurn).filter(
            ConversationTurn.status.in_(ACTIVE),
            ConversationTurn.updated_at < cutoff,
        ).update(
            {
                ConversationTurn.status: "interrupted",
                ConversationTurn.error: "服务重启或任务心跳中断，请先核对章节，再决定是否重试",
                ConversationTurn.updated_at: _utc_naive_now(),
            },
            synchronize_session=False,
        )
        db.commit()
        return int(count)
