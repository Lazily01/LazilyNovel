"""Task-level LLM profiles: one place for thinking, token budget and first-token SLA.

Call sites pass a profile name instead of sprinkling ``disable_reasoning`` /
``max_tokens`` literals.  Values are deliberately conservative; a profile is a
product decision, not a provider guess.
"""
from __future__ import annotations

from shared.constants import LONG_FORM_MAX_TOKENS

PROFILES: dict[str, dict] = {
    # 5-chapter skeleton: no reasoning, short first-token SLA, enough for JSON.
    "plan.skeleton": {
        "disable_reasoning": True,
        "max_tokens": 8192,
        "first_token_timeout": 20.0,
    },
    # Long-form skeleton (bible + first 10-12 chapters): thinking off for speed;
    # background enrichment fills later volumes after the book exists.
    "plan.full": {
        "disable_reasoning": True,
        # 首批只规划 10-12 章，但模型偶尔会多出几章；上限留足避免 JSON 被截断。
        "max_tokens": 8192,
        "first_token_timeout": 30.0,
    },
    "write": {
        "disable_reasoning": True,
        "max_tokens": LONG_FORM_MAX_TOKENS,
        "first_token_timeout": 30.0,
    },
    "review": {
        "disable_reasoning": True,
        "max_tokens": 8192,
        "first_token_timeout": 20.0,
    },
    "chat": {
        "disable_reasoning": True,
        "max_tokens": 2048,
        "first_token_timeout": 20.0,
    },
    "assist": {
        "disable_reasoning": True,
        "max_tokens": 600,
        "first_token_timeout": 20.0,
    },
}


def profile(name: str) -> dict:
    """Return a copy so callers cannot mutate the shared profile."""
    try:
        return dict(PROFILES[name])
    except KeyError as exc:
        raise ValueError(f"未知 LLM profile: {name}") from exc
