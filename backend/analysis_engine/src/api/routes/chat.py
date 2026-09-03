"""Chat conversation management REST endpoints."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from src.db import conversation_store, novel_store


router = APIRouter(tags=["chat"])


class CreateConversationRequest(BaseModel):
    title: str = "新对话"


# ── Conversations ────────────────────────────

@router.get("/novels/{novel_id}/conversations")
async def list_conversations(novel_id: str):
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    convs = await conversation_store.list_conversations(novel_id)
    return {"conversations": convs}


@router.post("/novels/{novel_id}/conversations")
async def create_conversation(novel_id: str, req: CreateConversationRequest):
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    conv = await conversation_store.create_conversation(novel_id, req.title)
    return conv


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    conv = await conversation_store.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="对话不存在")
    await conversation_store.delete_conversation(conversation_id)
    return {"ok": True}


# ── Messages ─────────────────────────────────

@router.get("/conversations/{conversation_id}/messages")
async def list_messages(conversation_id: str, limit: int = Query(100)):
    conv = await conversation_store.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="对话不存在")
    messages = await conversation_store.list_messages(conversation_id, limit)
    return {"messages": messages, "conversation": conv}
