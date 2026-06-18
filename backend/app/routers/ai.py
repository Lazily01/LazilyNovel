"""AI 写作路由：聊天 / 续写 / 内联补全 / 选区辅助 / 全文生成 / 导入。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.deps import (
    get_current_user,
    get_db,
    get_owned_chapter,
    get_text_config,
)
from app.exceptions import BadRequest, Conflict, PayloadTooLarge
from app.models.chapter import Chapter, ChatMessage
from app.models.user import User
from app.routers._sse import sse_event, sse_response
from app.schemas.chapter import ChatMessageIn
from app.services.text_model import (
    TextModelConfig,
    chat_stream,
    generate_novel,
    stream_ai_assist,
    stream_inline_complete,
)

logger = get_logger("routers.ai")

router = APIRouter(prefix="/api", tags=["ai"], dependencies=[Depends(get_current_user)])


# ─── /api/ai/assist ───────────────────────────────
@router.post("/ai/assist")
async def ai_assist(request: Request, cfg: TextModelConfig = Depends(get_text_config)):
    body = await request.json()
    action = body.get("action")
    text = (body.get("text") or "").strip()
    context = (body.get("context") or "").strip()

    async def gen():
        async for delta in stream_ai_assist(action, text, context, cfg):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/ai/inline-complete ──────────────────────
@router.post("/ai/inline-complete")
async def ai_inline_complete(request: Request, cfg: TextModelConfig = Depends(get_text_config)):
    body = await request.json()
    before = (body.get("before") or "").strip()
    after = (body.get("after") or "").strip()

    async def gen():
        async for delta in stream_inline_complete(before, after, cfg):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── /api/chapters/{id}/chat ──────────────────────
@router.post("/chapters/{chapter_id}/chat")
async def chat(
    body: ChatMessageIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if chapter.content_source == "import":
        raise Conflict("This chapter was imported and cannot use AI chat")

    chapter.content_source = "chat"
    user_msg = ChatMessage(
        user_id=user.id,
        chapter_id=chapter.id,
        role="user",
        content=body.content,
    )
    db.add(user_msg)
    db.commit()

    chapter_id = chapter.id
    story_id = chapter.story_id
    chapter_num = chapter.chapter_number

    all_chapters = (
        db.query(Chapter)
        .filter(
            Chapter.story_id == story_id,
            Chapter.chapter_number <= chapter_num,
        )
        .order_by(Chapter.chapter_number)
        .all()
    )
    history: list[dict] = []
    for ch in all_chapters:
        for m in ch.messages:
            history.append({"role": m.role, "content": m.content})

    collected: list[str] = []

    def save_partial() -> None:
        full = "".join(collected).strip()
        if not full:
            return
        msg = ChatMessage(
            user_id=user.id,
            chapter_id=chapter_id,
            role="assistant",
            content=f"{full}\n\n[已中止]",
        )
        db.add(msg)
        db.commit()

    async def gen():
        try:
            async for token in chat_stream(history, cfg):
                collected.append(token)
                yield sse_event("token", {"content": token})
            full = "".join(collected)
            db.add(
                ChatMessage(
                    user_id=user.id,
                    chapter_id=chapter_id,
                    role="assistant",
                    content=full,
                )
            )
            db.commit()
            yield sse_event("done", {"content": full})
        except asyncio.CancelledError:
            db.rollback()
            save_partial()
            raise
        except Exception as exc:
            db.rollback()
            persisted = db.get(ChatMessage, user_msg.id)
            if persisted:
                db.delete(persisted)
                db.commit()
            yield sse_event("error", {"error": str(exc)})

    return sse_response(gen())


@router.post("/chapters/{chapter_id}/generate-novel")
async def generate_novel_endpoint(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    if chapter.content_source == "import":
        raise Conflict("Imported chapters cannot generate AI novel text")

    history = [{"role": m.role, "content": m.content} for m in chapter.messages]
    if not history:
        raise BadRequest("No chat history to generate novel from")

    novel_content = await generate_novel(history, cfg)
    chapter.novel_content = novel_content
    chapter.content_source = "chat"
    db.add(
        ChatMessage(
            user_id=user.id,
            chapter_id=chapter.id,
            role="assistant",
            content=novel_content,
        )
    )
    db.commit()
    db.refresh(chapter)
    return chapter


@router.post("/chapters/{chapter_id}/import-novel")
async def import_novel(
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    body = await request.json()
    raw = body.get("content", "")
    if not isinstance(raw, str):
        raise BadRequest("content must be a string")
    text = raw.strip()
    if not text:
        raise BadRequest("content is empty")
    if len(text) > settings.max_imported_novel_chars:
        raise PayloadTooLarge(f"Novel too long. Max {settings.max_imported_novel_chars} chars")
    if chapter.content_source == "chat" or chapter.messages:
        raise Conflict("This chapter already uses AI chat. Create a new chapter to import.")
    if chapter.images:
        raise Conflict("This chapter already has manga images. Create a new chapter to import.")

    db.query(ChatMessage).filter(ChatMessage.chapter_id == chapter.id).delete()
    db.add(
        ChatMessage(
            user_id=user.id,
            chapter_id=chapter.id,
            role="user",
            content=text,
        )
    )
    chapter.novel_content = text
    chapter.content_source = "import"
    db.commit()
    db.refresh(chapter)
    return chapter
