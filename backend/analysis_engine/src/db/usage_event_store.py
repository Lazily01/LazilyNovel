"""CRUD operations for analyzer_usage_events table — anonymous local analytics."""

import logging

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind

logger = logging.getLogger(__name__)


async def record_event(event_type: str, metadata: dict | None = None) -> None:
    """Insert a usage event."""
    conn = await get_connection()
    try:
        await conn.execute(
            jsonb_bind(
                "INSERT INTO analyzer_usage_events (event_type, metadata) "
                "VALUES (:event_type, :metadata)",
                "metadata",
            ),
            {"event_type": event_type, "metadata": metadata or {}},
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_event_stats(days: int = 30) -> list[dict]:
    """Get event type frequency counts for the last N days."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT event_type, COUNT(*) as count
                FROM analyzer_usage_events
                WHERE created_at >= NOW() - make_interval(days => :days)
                GROUP BY event_type
                ORDER BY count DESC
                """
            ),
            {"days": days},
        )
        return [{"event_type": r[0], "count": r[1]} for r in result.fetchall()]
    finally:
        await conn.close()


async def get_daily_trend(days: int = 30) -> list[dict]:
    """Get daily event counts for the last N days."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT created_at::date as day, COUNT(*) as count
                FROM analyzer_usage_events
                WHERE created_at >= NOW() - make_interval(days => :days)
                GROUP BY day
                ORDER BY day
                """
            ),
            {"days": days},
        )
        return [{"day": r[0], "count": r[1]} for r in result.fetchall()]
    finally:
        await conn.close()


async def get_total_count() -> int:
    """Get total event count."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text("SELECT COUNT(*) FROM analyzer_usage_events")
        )
        return result.scalar_one()
    finally:
        await conn.close()


async def clear_all_events() -> int:
    """Delete all usage events. Returns number of deleted rows."""
    conn = await get_connection()
    try:
        result = await conn.execute(text("DELETE FROM analyzer_usage_events"))
        await conn.commit()
        return result.rowcount
    finally:
        await conn.close()
