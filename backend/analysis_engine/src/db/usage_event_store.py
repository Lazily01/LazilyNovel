"""CRUD operations for analyzer_usage_events table — anonymous local analytics."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from sqlalchemy import cast, Date, delete, func, select

from shared.models.analyzer import AnalyzerUsageEvent
from src.db.database import async_session

logger = logging.getLogger(__name__)


async def record_event(event_type: str, metadata: dict | None = None) -> None:
    """Insert a usage event."""
    async with async_session() as session:
        session.add(
            AnalyzerUsageEvent(event_type=event_type, metadata_json=metadata or {})
        )
        await session.commit()


async def get_event_stats(days: int = 30) -> list[dict]:
    """Get event type frequency counts for the last N days."""
    async with async_session() as session:
        result = await session.execute(
            select(AnalyzerUsageEvent.event_type, func.count().label("count"))
            .where(
                AnalyzerUsageEvent.created_at
                >= func.now() - func.make_interval(0, 0, 0, days)
            )
            .group_by(AnalyzerUsageEvent.event_type)
            .order_by(func.count().desc())
        )
        return [{"event_type": r[0], "count": r[1]} for r in result]


async def get_daily_trend(days: int = 30) -> list[dict]:
    """Get daily event counts for the last N days."""
    day_expr = cast(AnalyzerUsageEvent.created_at, Date)
    async with async_session() as session:
        result = await session.execute(
            select(day_expr.label("day"), func.count().label("count"))
            .where(
                AnalyzerUsageEvent.created_at
                >= func.now() - func.make_interval(0, 0, 0, days)
            )
            .group_by(day_expr)
            .order_by(day_expr)
        )
        return [{"day": r[0], "count": r[1]} for r in result]


async def get_total_count() -> int:
    """Get total event count."""
    async with async_session() as session:
        return (
            await session.execute(select(func.count()).select_from(AnalyzerUsageEvent))
        ).scalar_one()


async def clear_all_events() -> int:
    """Delete all usage events. Returns number of deleted rows."""
    async with async_session() as session:
        result = await session.execute(delete(AnalyzerUsageEvent))
        await session.commit()
        return result.rowcount
