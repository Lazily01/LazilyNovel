"""CRUD operations for analyzer_conversations and analyzer_messages tables."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import uuid

from sqlalchemy import delete, func, select, update

from shared.models.analyzer import AnalyzerConversation, AnalyzerMessage
from src.db.database import async_session, model_to_dict


async def create_conversation(
    novel_id: str,
    title: str = "新对话",
) -> dict:
    """Create a new conversation and return it."""
    conv_id = str(uuid.uuid4())
    async with async_session() as session:
        session.add(AnalyzerConversation(id=conv_id, novel_id=novel_id, title=title))
        await session.commit()
    return await get_conversation(conv_id)


async def list_conversations(novel_id: str) -> list[dict]:
    """List all conversations for a novel, newest first."""
    async with async_session() as session:
        result = await session.execute(
            select(AnalyzerConversation)
            .where(AnalyzerConversation.novel_id == novel_id)
            .order_by(AnalyzerConversation.updated_at.desc())
        )
        convs = list(result.scalars())
        ids = [c.id for c in convs]
        counts: dict[str, int] = {}
        if ids:
            for conv_id, cnt in (
                await session.execute(
                    select(AnalyzerMessage.conversation_id, func.count())
                    .where(AnalyzerMessage.conversation_id.in_(ids))
                    .group_by(AnalyzerMessage.conversation_id)
                )
            ):
                counts[conv_id] = cnt
        return [
            {**model_to_dict(c), "message_count": counts.get(c.id, 0)}
            for c in convs
        ]


async def get_conversation(conversation_id: str) -> dict | None:
    """Get a single conversation by ID."""
    async with async_session() as session:
        conv = await session.get(AnalyzerConversation, conversation_id)
        return model_to_dict(conv) if conv is not None else None


async def update_conversation_title(
    conversation_id: str, title: str
) -> None:
    """Update conversation title."""
    async with async_session() as session:
        await session.execute(
            update(AnalyzerConversation)
            .where(AnalyzerConversation.id == conversation_id)
            .values(title=title, updated_at=func.now())
        )
        await session.commit()


async def delete_conversation(conversation_id: str) -> None:
    """Delete a conversation and all its messages (CASCADE)."""
    async with async_session() as session:
        await session.execute(
            delete(AnalyzerConversation).where(AnalyzerConversation.id == conversation_id)
        )
        await session.commit()


async def add_message(
    conversation_id: str,
    role: str,
    content: str,
    sources_json: list | None = None,
) -> dict:
    """Add a message to a conversation."""
    async with async_session() as session:
        msg = AnalyzerMessage(
            conversation_id=conversation_id,
            role=role,
            content=content,
            sources_json=sources_json,
        )
        session.add(msg)
        # Update conversation timestamp
        await session.execute(
            update(AnalyzerConversation)
            .where(AnalyzerConversation.id == conversation_id)
            .values(updated_at=func.now())
        )
        await session.commit()
        await session.refresh(msg)
        return model_to_dict(msg)


async def list_messages(
    conversation_id: str, limit: int = 100
) -> list[dict]:
    """List messages in a conversation, oldest first."""
    async with async_session() as session:
        result = await session.execute(
            select(AnalyzerMessage)
            .where(AnalyzerMessage.conversation_id == conversation_id)
            .order_by(AnalyzerMessage.id.asc())
            .limit(limit)
        )
        results = []
        for msg in result.scalars():
            d = model_to_dict(msg)
            d["sources"] = d.get("sources_json") or []
            del d["sources_json"]
            results.append(d)
        return results


async def get_recent_messages(
    conversation_id: str, limit: int = 10
) -> list[dict]:
    """Get the most recent messages for context building."""
    async with async_session() as session:
        result = await session.execute(
            select(AnalyzerMessage.role, AnalyzerMessage.content)
            .where(AnalyzerMessage.conversation_id == conversation_id)
            .order_by(AnalyzerMessage.id.desc())
            .limit(limit)
        )
        rows = result.all()
        return [{"role": r[0], "content": r[1]} for r in reversed(rows)]
