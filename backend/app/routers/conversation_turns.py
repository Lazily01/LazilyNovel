"""Create, inspect and explicitly stop server-owned conversation turns."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.exceptions import NotFound
from app.models.ai_conversation import AiConversation
from app.routers.ai_conversations import ChatSendIn
from app.routers._sse import sse_event, sse_response
from app.services import conversation_turns
from shared.models.user import User

router = APIRouter(prefix="/api", tags=["conversation-turns"], dependencies=[Depends(get_current_user)])


class TurnCreateIn(ChatSendIn):
    request_id: UUID


class TurnOut(BaseModel):
    id: int
    conversation_id: int
    request_id: str
    content: str
    status: str
    stop_requested: bool
    reply: str
    chapter_preview: str
    tool_events: list[dict]
    suggest_save: bool
    error: str | None
    created_at: str
    updated_at: str


def _owned_conversation(conversation_id: int, db: Session, user: User) -> AiConversation:
    conv = db.query(AiConversation).filter_by(id=conversation_id, user_id=user.id).first()
    if conv is None:
        raise NotFound("对话不存在")
    return conv


@router.post("/conversations/{conversation_id}/turns", response_model=TurnOut)
async def start_turn(
    conversation_id: int,
    body: TurnCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Accept once, then run independently of this HTTP request."""
    conv = _owned_conversation(conversation_id, db, user)
    if body.chapter_number is not None:
        from shared.models.chapter import Chapter
        if db.query(Chapter.id).filter_by(story_id=conv.story_id, chapter_number=body.chapter_number).first() is None:
            raise NotFound("当前章节不存在")
    if body.endpoint_id is not None:
        from app.deps import get_text_config_for_task
        get_text_config_for_task(user, db, endpoint_id=body.endpoint_id)
    turn, created = conversation_turns.create_turn(
        conversation_id=conversation_id, user_id=user.id,
        request_id=str(body.request_id), content=body.content,
        quote=body.quote, chapter_context=body.chapter_context, endpoint_id=body.endpoint_id,
        chapter_number=body.chapter_number,
    )
    if created:
        conversation_turns.launch_turn(turn.id)
    return conversation_turns.turn_out(turn)


@router.get("/conversations/{conversation_id}/latest-turn", response_model=TurnOut | None)
def latest_turn(
    conversation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _owned_conversation(conversation_id, db, user)
    turn = conversation_turns.latest_turn(conversation_id, user.id)
    return conversation_turns.turn_out(turn) if turn else None


@router.get("/conversation-turns/{turn_id}", response_model=TurnOut)
def get_turn(turn_id: int, since: str | None = None, user: User = Depends(get_current_user)):
    turn = conversation_turns.get_owned_turn(turn_id, user.id)
    if since == turn.updated_at.isoformat():
        return Response(status_code=204)
    return conversation_turns.turn_out(turn)


@router.get("/conversation-turns/{turn_id}/events")
async def stream_turn_events(
    turn_id: int,
    request: Request,
    after: int = 0,
    user: User = Depends(get_current_user),
):
    turn = conversation_turns.get_owned_turn(turn_id, user.id)

    async def gen():
        if not conversation_turns.has_live_turn(turn_id):
            if turn.reply:
                yield sse_event("reply_snapshot", turn.reply)
            if turn.status == "succeeded":
                yield sse_event("done", {
                    "message": turn.reply,
                    "suggest_save": bool(turn.suggest_save),
                })
            elif turn.status == "cancelled":
                yield sse_event("cancelled", turn.reply or "")
            elif turn.status in ("failed", "interrupted"):
                yield sse_event("error", turn.error or "生成中断，请重试")
            return

        async for ev in conversation_turns.subscribe_live_turn(turn_id, after):
            if await request.is_disconnected():
                return
            yield {
                **sse_event(str(ev["event"]), str(ev["data"])),
                "id": str(ev["seq"]),
            }

    return sse_response(gen(), ping=10)


@router.post("/conversation-turns/{turn_id}/stop", response_model=TurnOut)
def stop_turn(turn_id: int, user: User = Depends(get_current_user)):
    return conversation_turns.turn_out(conversation_turns.request_stop(turn_id, user.id))
