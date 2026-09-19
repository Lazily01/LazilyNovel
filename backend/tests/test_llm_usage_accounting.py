"""Anthropic 口径的 token 用量必须把 prompt 缓存的读/写算进来。

回归背景（2026-09-20 实测原始响应体）：火山方舟 Anthropic 兼容端点命中 prompt 缓存时
input_tokens 只报未缓存的部分 ——
{"input_tokens": 53, "output_tokens": 18432,
 "cache_creation_input_tokens": 0, "cache_read_input_tokens": 12608}
只读 input_tokens 会把 12,608 报成 53（≈0.4%），用量/成本全线低估。
抽取链路每章都带同一个 25KB 系统提示，缓存命中是常态，所以这是默认情况而非边角。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.llm.usage import anthropic_input_tokens, anthropic_output_tokens  # noqa: E402

# 抓到的真实响应体（原样抄，别改）
_REAL_CACHED = {
    "input_tokens": 53,
    "output_tokens": 18432,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 12608,
}


def test_cached_input_counted():
    assert anthropic_input_tokens(_REAL_CACHED) == 12661
    assert anthropic_output_tokens(_REAL_CACHED) == 18432


def test_uncached_unchanged():
    """没命中缓存时与从前一致（input_tokens 就是全部）。"""
    plain = {"input_tokens": 1930, "output_tokens": 64}
    assert anthropic_input_tokens(plain) == 1930


def test_cache_creation_counted():
    """首次写缓存时全部出现在 cache_creation_input_tokens，input_tokens 可能为 0。"""
    cold = {"input_tokens": 0, "output_tokens": 100, "cache_creation_input_tokens": 8000}
    assert anthropic_input_tokens(cold) == 8000


def test_missing_usage_is_zero():
    assert anthropic_input_tokens(None) == 0
    assert anthropic_input_tokens({}) == 0
    assert anthropic_output_tokens(None) == 0
