"""CRUD operations for analyzer_entity_dictionary and analyzer_novels.prescan_status."""

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind
from src.models.entity_dict import EntityDictEntry


async def insert_batch(novel_id: str, entries: list[EntityDictEntry]) -> int:
    """Batch insert dictionary entries. Upsert on (novel_id, name) for dedup."""
    if not entries:
        return 0
    conn = await get_connection()
    try:
        await conn.execute(
            jsonb_bind(
                """
                INSERT INTO analyzer_entity_dictionary
                    (novel_id, name, entity_type, frequency, confidence, aliases, source, sample_context)
                VALUES (:novel_id, :name, :entity_type, :frequency, :confidence, :aliases, :source, :sample_context)
                ON CONFLICT(novel_id, name) DO UPDATE SET
                    entity_type = EXCLUDED.entity_type,
                    frequency = EXCLUDED.frequency,
                    confidence = EXCLUDED.confidence,
                    aliases = EXCLUDED.aliases,
                    source = EXCLUDED.source,
                    sample_context = EXCLUDED.sample_context
                """,
                "aliases",
            ),
            [
                {
                    "novel_id": novel_id,
                    "name": e.name,
                    "entity_type": e.entity_type,
                    "frequency": e.frequency,
                    "confidence": e.confidence,
                    "aliases": e.aliases,
                    "source": e.source,
                    "sample_context": e.sample_context,
                }
                for e in entries
            ],
        )
        await conn.commit()
        return len(entries)
    finally:
        await conn.close()


def _entry_from_row(row) -> EntityDictEntry:
    d = dict(row._mapping)
    return EntityDictEntry(
        name=d["name"],
        entity_type=d["entity_type"] or "unknown",
        frequency=d["frequency"],
        confidence=d["confidence"],
        aliases=d["aliases"] or [],
        source=d["source"],
        sample_context=d["sample_context"],
    )


async def get_all(novel_id: str) -> list[EntityDictEntry]:
    """Get all dictionary entries for a novel, ordered by frequency DESC."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT name, entity_type, frequency, confidence, aliases, source, sample_context
                FROM analyzer_entity_dictionary
                WHERE novel_id = :novel_id
                ORDER BY frequency DESC
                """
            ),
            {"novel_id": novel_id},
        )
        return [_entry_from_row(row) for row in result.fetchall()]
    finally:
        await conn.close()


async def get_by_type(
    novel_id: str, entity_type: str, limit: int = 50
) -> list[EntityDictEntry]:
    """Get dictionary entries filtered by entity type."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT name, entity_type, frequency, confidence, aliases, source, sample_context
                FROM analyzer_entity_dictionary
                WHERE novel_id = :novel_id AND entity_type = :entity_type
                ORDER BY frequency DESC
                LIMIT :limit
                """
            ),
            {"novel_id": novel_id, "entity_type": entity_type, "limit": limit},
        )
        return [_entry_from_row(row) for row in result.fetchall()]
    finally:
        await conn.close()


async def delete_all(novel_id: str) -> int:
    """Delete all dictionary entries for a novel. Returns deleted count."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text("DELETE FROM analyzer_entity_dictionary WHERE novel_id = :novel_id"),
            {"novel_id": novel_id},
        )
        await conn.commit()
        return result.rowcount
    finally:
        await conn.close()


async def get_prescan_status(novel_id: str) -> str:
    """Get prescan status for a novel. Returns 'pending' if not found."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text("SELECT prescan_status FROM analyzer_novels WHERE id = :id"),
            {"id": novel_id},
        )
        row = result.fetchone()
        if row is None:
            return "pending"
        return row[0] or "pending"
    finally:
        await conn.close()


async def update_prescan_status(novel_id: str, status: str) -> None:
    """Update prescan status for a novel."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                "UPDATE analyzer_novels SET prescan_status = :status, "
                "updated_at = NOW() WHERE id = :id"
            ),
            {"status": status, "id": novel_id},
        )
        await conn.commit()
    finally:
        await conn.close()
