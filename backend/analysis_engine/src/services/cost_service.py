"""Cost estimation and budget tracking for cloud LLM analysis."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.analyzer import AnalyzerAppSetting
from src.db.database import async_session

_DEFAULT_MONTHLY_BUDGET_CNY = 50.0

# 定价表单一来源：主应用 app.services.pricing（与写作侧成本可视化共享）
from app.services.pricing import get_pricing

# ── Monthly budget & usage tracking ──────────────────


def _monthly_key() -> str:
    """Return user_state key for current month, e.g. 'cost_2026_02'."""
    return f"cost_{datetime.now().strftime('%Y_%m')}"


async def _get_setting(key: str) -> str | None:
    async with async_session() as session:
        row = await session.execute(
            select(AnalyzerAppSetting.value).where(AnalyzerAppSetting.key == key)
        )
        return row.scalar_one_or_none()


async def _upsert_setting(key: str, value: str) -> None:
    async with async_session() as session:
        stmt = (
            pg_insert(AnalyzerAppSetting)
            .values(key=key, value=value, updated_at=func.now())
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[AnalyzerAppSetting.key],
            set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
        )
        await session.execute(stmt)
        await session.commit()


async def get_monthly_budget() -> float:
    """Get monthly budget in CNY. Default ¥50."""
    raw = await _get_setting("budget_monthly_cny")
    if raw:
        try:
            return float(raw)
        except (ValueError, TypeError):
            pass
    return _DEFAULT_MONTHLY_BUDGET_CNY


async def set_monthly_budget(amount_cny: float) -> None:
    """Set monthly budget in CNY."""
    await _upsert_setting("budget_monthly_cny", str(amount_cny))


async def get_monthly_usage() -> dict:
    """Get current month's cumulative usage.

    Returns dict with keys: usd, cny, input_tokens, output_tokens.
    """
    raw = await _get_setting(_monthly_key())
    if raw:
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            pass
    return {"usd": 0.0, "cny": 0.0, "input_tokens": 0, "output_tokens": 0}


async def add_monthly_usage(
    cost_usd: float, cost_cny: float, input_tokens: int, output_tokens: int,
) -> dict:
    """Add to current month's cumulative usage. Returns updated totals."""
    key = _monthly_key()
    current = await get_monthly_usage()
    current["usd"] = round(current["usd"] + cost_usd, 4)
    current["cny"] = round(current["cny"] + cost_cny, 2)
    current["input_tokens"] = current["input_tokens"] + input_tokens
    current["output_tokens"] = current["output_tokens"] + output_tokens

    await _upsert_setting(key, json.dumps(current))
    return current
