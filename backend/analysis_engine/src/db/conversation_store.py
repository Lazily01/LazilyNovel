"""CRUD operations for analyzer_conversations and analyzer_messages tables."""

import uuid

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind, row_to_dict


async def create_conversation(
    novel_id: str,
    title: str = "新对话",
) -> dict:
    """Create a new conversation and return it."""
    conv_id = str(uuid.uuid4())
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """
                INSERT INTO analyzer_conversations (id, novel_id, title)
                VALUES (:id, :novel_id, :title)
                """
            ),
            {"id": conv_id, "novel_id": novel_id, "title": title},
        )
        await conn.commit()
    finally:
        await conn.close()
    return await get_conversation(conv_id)


async def list_conversations(novel_id: str) -> list[dict]:
    """List all conversations for a novel, newest first."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT c.*, (
                    SELECT COUNT(*) FROM analyzer_messages m
                    WHERE m.conversation_id = c.id
                ) as message_count
                FROM analyzer_conversations c
                WHERE c.novel_id = :novel_id
                ORDER BY c.updated_at DESC
                """
            ),
            {"novel_id": novel_id},
        )
        return [row_to_dict(row) for row in result.fetchall()]
    finally:
        await conn.close()


async def get_conversation(conversation_id: str) -> dict | None:
    """Get a single conversation by ID."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text("SELECT * FROM analyzer_conversations WHERE id = :id"),
            {"id": conversation_id},
        )
        return row_to_dict(result.fetchone())
    finally:
        await conn.close()


async def update_conversation_title(
    conversation_id: str, title: str
) -> None:
    """Update conversation title."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """
                UPDATE analyzer_conversations
                SET title = :title, updated_at = NOW()
                WHERE id = :id
                """
            ),
            {"title": title, "id": conversation_id},
        )
        await conn.commit()
    finally:
        await conn.close()


async def delete_conversation(conversation_id: str) -> None:
    """Delete a conversation and all its messages (CASCADE)."""
    conn = await get_connection()
    try:
        await conn.execute(
            text("DELETE FROM analyzer_conversations WHERE id = :id"),
            {"id": conversation_id},
        )
        await conn.commit()
    finally:
        await conn.close()


async def add_message(
    conversation_id: str,
    role: str,
    content: str,
    sources_json: list | None = None,
) -> dict:
    """Add a message to a conversation."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            jsonb_bind(
                """
                INSERT INTO analyzer_messages
                    (conversation_id, role, content, sources_json)
                VALUES (:conversation_id, :role, :content, :sources_json)
                RETURNING id
                """,
                "sources_json",
            ),
            {
                "conversation_id": conversation_id,
                "role": role,
                "content": content,
                "sources_json": sources_json,
            },
        )
        msg_id = result.scalar_one()
        # Update conversation timestamp
        await conn.execute(
            text(
                """
                UPDATE analyzer_conversations SET updated_at = NOW()
                WHERE id = :id
                """
            ),
            {"id": conversation_id},
        )
        await conn.commit()
        result2 = await conn.execute(
            text("SELECT * FROM analyzer_messages WHERE id = :id"),
            {"id": msg_id},
        )
        return row_to_dict(result2.fetchone())
    finally:
        await conn.close()


async def list_messages(
    conversation_id: str, limit: int = 100
) -> list[dict]:
    """List messages in a conversation, oldest first."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, conversation_id, role, content, sources_json, created_at
                FROM analyzer_messages
                WHERE conversation_id = :conversation_id
                ORDER BY id ASC
                LIMIT :limit
                """
            ),
            {"conversation_id": conversation_id, "limit": limit},
        )
        results = []
        for row in result.fetchall():
            d = row_to_dict(row)
            d["sources"] = d.get("sources_json") or []
            del d["sources_json"]
            results.append(d)
        return results
    finally:
        await conn.close()


async def get_recent_messages(
    conversation_id: str, limit: int = 10
) -> list[dict]:
    """Get the most recent messages for context building."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT role, content FROM analyzer_messages
                WHERE conversation_id = :conversation_id
                ORDER BY id DESC
                LIMIT :limit
                """
            ),
            {"conversation_id": conversation_id, "limit": limit},
        )
        rows = result.fetchall()
        return [row_to_dict(row) for row in reversed(rows)]
    finally:
        await conn.close()
