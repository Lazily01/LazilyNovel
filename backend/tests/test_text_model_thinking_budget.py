from collections.abc import AsyncGenerator

import pytest

from app.services import text_model








# ─── 输出上限钳制 ────────────────────────────────────


def _openai_config(**kwargs) -> text_model.TextModelConfig:
    return text_model.TextModelConfig(
        api_key="test-key",
        base_url="https://example.invalid/v1",
        model="glm-test",
        protocol="openai",
        **kwargs,
    )


def test_output_cap_prefers_endpoint_config_over_default():
    default_cfg = _openai_config()
    assert text_model._output_cap(default_cfg) == text_model._DEFAULT_MAX_OUTPUT_TOKENS_CAP

    custom_cfg = _openai_config(max_output_tokens=32768)
    assert text_model._output_cap(custom_cfg) == 32768


def test_clamp_output_tokens_truncates_oversized_request():
    cfg = _openai_config(max_output_tokens=8192)
    payload = {"max_tokens": 262144}
    text_model._clamp_output_tokens(payload, cfg)
    assert payload["max_tokens"] == 8192

    # 未超限的请求原样保留
    payload = {"max_tokens": 800}
    text_model._clamp_output_tokens(payload, cfg)
    assert payload["max_tokens"] == 800
