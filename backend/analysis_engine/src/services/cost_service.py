"""Cost estimation and budget tracking for cloud LLM analysis."""

from __future__ import annotations

import json
from datetime import datetime

_DEFAULT_MONTHLY_BUDGET_CNY = 50.0

# ── Pricing per 1M tokens (USD) ─────────────────────

_PRICING: dict[str, tuple[float, float]] = {
    # (input_per_1m, output_per_1m) in USD
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "MiniMax-M2.7": (0.14, 1.10),
    "MiniMax-M2.5": (0.14, 1.10),
    "qwen-plus": (0.28, 0.83),
    "moonshot-v1-auto": (0.69, 0.69),
    "glm-4-flash": (0.0, 0.0),
}

_DEFAULT_PRICING = (0.50, 1.50)  # conservative fallback


def get_pricing(model: str) -> tuple[float, float]:
    """Get (input_per_1m, output_per_1m) pricing for a model."""
    # Try exact match first
    if model in _PRICING:
        return _PRICING[model]
    # Try prefix match (e.g., "deepseek-chat-v2" → "deepseek-chat")
    for key, pricing in _PRICING.items():
        if model.startswith(key.split("-")[0]):
            return pricing
    return _DEFAULT_PRICING


# ── Monthly budget & usage tracking ──────────────────


def _monthly_key() -> str:
    """Return user_state key for current month, e.g. 'cost_2026_02'."""
    return f"cost_{datetime.now().strftime('%Y_%m')}"


async def get_monthly_budget() -> float:
    """Get monthly budget in CNY. Default ¥50."""
    from sqlalchemy import text

    from src.db.database import get_connection

    conn = await get_connection()
    try:
        result = await conn.execute(
            text("SELECT value FROM analyzer_app_settings WHERE key = :key"),
            {"key": "budget_monthly_cny"},
        )
        row = result.fetchone()
        if row:
            try:
                return float(row[0])
            except (ValueError, TypeError):
                pass
    finally:
        await conn.close()
    return _DEFAULT_MONTHLY_BUDGET_CNY


async def set_monthly_budget(amount_cny: float) -> None:
    """Set monthly budget in CNY."""
    from sqlalchemy import text

    from src.db.database import get_connection

    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """INSERT INTO analyzer_app_settings (key, value, updated_at)
                   VALUES ('budget_monthly_cny', :value, NOW())
                   ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at"""
            ),
            {"value": str(amount_cny)},
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_monthly_usage() -> dict:
    """Get current month's cumulative usage.

    Returns dict with keys: usd, cny, input_tokens, output_tokens.
    """
    from sqlalchemy import text

    from src.db.database import get_connection

    conn = await get_connection()
    try:
        result = await conn.execute(
            text("SELECT value FROM analyzer_app_settings WHERE key = :key"),
            {"key": _monthly_key()},
        )
        row = result.fetchone()
        if row:
            try:
                return json.loads(row[0])
            except (json.JSONDecodeError, TypeError):
                pass
    finally:
        await conn.close()
    return {"usd": 0.0, "cny": 0.0, "input_tokens": 0, "output_tokens": 0}


async def add_monthly_usage(
    cost_usd: float, cost_cny: float, input_tokens: int, output_tokens: int,
) -> dict:
    """Add to current month's cumulative usage. Returns updated totals."""
    from sqlalchemy import text

    from src.db.database import get_connection

    key = _monthly_key()
    current = await get_monthly_usage()
    current["usd"] = round(current["usd"] + cost_usd, 4)
    current["cny"] = round(current["cny"] + cost_cny, 2)
    current["input_tokens"] = current["input_tokens"] + input_tokens
    current["output_tokens"] = current["output_tokens"] + output_tokens

    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """INSERT INTO analyzer_app_settings (key, value, updated_at)
                   VALUES (:key, :value, NOW())
                   ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at"""
            ),
            {"key": key, "value": json.dumps(current)},
        )
        await conn.commit()
    finally:
        await conn.close()

    return current
