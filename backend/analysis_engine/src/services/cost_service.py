"""Cost estimation and budget tracking for cloud LLM analysis."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import math
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerAppSetting
from src.db.database import async_session

_DEFAULT_MONTHLY_BUDGET_CNY = 50.0

# 定价表单一来源：shared.pricing（主应用与引擎共用的数据底座）
from shared.pricing import get_pricing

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
    async with async_session() as session:
        result = await session.execute(
            select(AnalyzerAppSetting.key, AnalyzerAppSetting.value).where(AnalyzerAppSetting.key == _monthly_key())
        )
        row = result.one_or_none()
        return _decode_usage(row.value) if row is not None else _empty_usage()


def _empty_usage() -> dict:
    return {"usd": 0.0, "cny": 0.0, "input_tokens": 0, "output_tokens": 0}


def _validate_usage(cost_usd, cost_cny, input_tokens, output_tokens) -> None:
    for value in (cost_usd, cost_cny):
        try:
            valid = type(value) in (int, float) and value >= 0 and math.isfinite(value)
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError("Monthly cost estimates must be finite, nonnegative numbers")
    for value in (input_tokens, output_tokens):
        if type(value) is not int or value < 0:
            raise ValueError("Monthly token estimates must be nonnegative integers")


def _unique_object(pairs) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key in monthly cost estimate")
        result[key] = value
    return result


def _decode_usage(raw) -> dict:
    try:
        current = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(current, dict) or not {"usd", "cny", "input_tokens", "output_tokens"}.issubset(current):
            raise ValueError("Invalid monthly usage shape")
        _validate_usage(current["usd"], current["cny"], current["input_tokens"], current["output_tokens"])
        # Also reject nonstandard JSON constants in any extra metadata field.
        json.dumps(current, allow_nan=False)
        return current
    except (ValueError, TypeError, OverflowError) as error:
        raise ValueError("Stored monthly cost estimate is invalid; its existing value was preserved") from error


async def add_monthly_usage(
    cost_usd: float, cost_cny: float, input_tokens: int, output_tokens: int,
) -> dict:
    """Atomically add an analysis estimate, independently of actual billing."""
    _validate_usage(cost_usd, cost_cny, input_tokens, output_tokens)
    key = _monthly_key()
    async with async_session() as session:
        async with session.begin():
            # A missing row cannot be locked. Bootstrap it without overwriting
            # an existing estimate; a concurrent first insert waits on its key.
            await session.execute(
                pg_insert(AnalyzerAppSetting)
                .values(key=key, value=json.dumps(_empty_usage()), updated_at=func.now())
                .on_conflict_do_nothing(index_elements=[AnalyzerAppSetting.key])
            )
            result = await session.execute(
                select(AnalyzerAppSetting.value).where(AnalyzerAppSetting.key == key).with_for_update()
            )
            current = _decode_usage(result.scalar_one())
            # Preserve tiny increments. Rounding each request to display
            # precision previously discarded subcent estimates altogether.
            current["usd"] = float(Decimal(str(current["usd"])) + Decimal(str(cost_usd)))
            current["cny"] = float(Decimal(str(current["cny"])) + Decimal(str(cost_cny)))
            current["input_tokens"] += input_tokens
            current["output_tokens"] += output_tokens
            _validate_usage(current["usd"], current["cny"], current["input_tokens"], current["output_tokens"])
            await session.execute(
                update(AnalyzerAppSetting.__table__).where(AnalyzerAppSetting.key == key)
                .values(value=json.dumps(current, allow_nan=False), updated_at=func.now())
            )
        return current
