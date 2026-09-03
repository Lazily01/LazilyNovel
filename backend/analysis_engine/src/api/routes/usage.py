"""Usage analytics — local anonymous event tracking."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import APIRouter, Query
from pydantic import BaseModel

router = APIRouter(prefix="/usage", tags=["usage"])


class TrackEventRequest(BaseModel):
    event_type: str
    metadata: dict | None = None


async def _is_tracking_enabled() -> bool:
    """Check if usage tracking is enabled (default: True)."""
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerAppSetting
    from src.db.database import async_session

    try:
        async with async_session() as session:
            value = await session.scalar(
                select(AnalyzerAppSetting.value).where(
                    AnalyzerAppSetting.key == "tracking_enabled"
                )
            )
        return value != "false"
    except Exception:
        return True


@router.post("/track")
async def track_event(body: TrackEventRequest):
    """Record a usage event (anonymous, local only)."""
    from src.db import usage_event_store

    if not await _is_tracking_enabled():
        return {"ok": False, "reason": "tracking_disabled"}

    await usage_event_store.record_event(body.event_type, body.metadata)
    return {"ok": True}


@router.get("/stats")
async def get_stats(days: int = Query(default=30, ge=1, le=365)):
    """Get event frequency stats for the last N days."""
    from src.db import usage_event_store

    stats = await usage_event_store.get_event_stats(days)
    trend = await usage_event_store.get_daily_trend(days)
    total = await usage_event_store.get_total_count()

    return {
        "total_events": total,
        "by_type": stats,
        "daily_trend": trend,
        "days": days,
    }


@router.delete("/clear")
async def clear_events():
    """Delete all collected usage events."""
    from src.db import usage_event_store

    deleted = await usage_event_store.clear_all_events()
    return {"ok": True, "deleted": deleted}


@router.get("/tracking-enabled")
async def get_tracking_status():
    """Get current tracking enabled/disabled status."""
    enabled = await _is_tracking_enabled()
    return {"enabled": enabled}


@router.put("/tracking-enabled")
async def set_tracking_status(body: dict):
    """Set tracking enabled/disabled."""
    from sqlalchemy import func
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from shared.models.analyzer import AnalyzerAppSetting
    from src.db.database import async_session

    enabled = body.get("enabled", True)
    async with async_session() as session:
        await session.execute(
            pg_insert(AnalyzerAppSetting)
            .values(key="tracking_enabled", value=str(enabled).lower())
            .on_conflict_do_update(
                index_elements=[AnalyzerAppSetting.key],
                set_={"value": str(enabled).lower(), "updated_at": func.now()},
            )
        )
        await session.commit()
    return {"ok": True, "enabled": enabled}
