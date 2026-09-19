"""Anthropic 口径的 token 用量换算。

2026-09-20 实测（火山方舟 Anthropic 兼容端点，抓的原始响应体）::

    {"input_tokens": 53, "output_tokens": 18432,
     "cache_creation_input_tokens": 0, "cache_read_input_tokens": 12608}

命中 prompt 缓存时，`input_tokens` 只报**未缓存的那部分**，其余落在
`cache_read_input_tokens` / `cache_creation_input_tokens`。
只读 `input_tokens` 就会把 12,608 报成 53（≈0.4%）——用量、成本、配额守卫全线低估。

抽取链路每章都带同一个 25KB 系统提示，缓存命中是常态，
所以这个偏差不是边角情况，而是**默认情况**。
"""

from __future__ import annotations

_ANTHROPIC_INPUT_KEYS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def anthropic_input_tokens(usage: dict | None) -> int:
    """Anthropic usage 的输入 token 总数（含缓存读写）。"""
    u = usage or {}
    return sum(int(u.get(k) or 0) for k in _ANTHROPIC_INPUT_KEYS)


def anthropic_output_tokens(usage: dict | None) -> int:
    """Anthropic usage 的输出 token 数（输出无缓存变体）。"""
    return int((usage or {}).get("output_tokens") or 0)
