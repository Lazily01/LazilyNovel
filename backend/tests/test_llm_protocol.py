from __future__ import annotations

import pytest

from app.exceptions import BadRequest
from app.services.text_model import build_text_config, normalize_text_protocol


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("openai", "openai"),
        (" OPENAI ", "openai"),
        ("'openai'", "openai"),
        ('"openai"', "openai"),
    ],
)
def test_normalize_text_protocol(raw: str, expected: str) -> None:
    assert normalize_text_protocol(raw) == expected


def test_normalize_text_protocol_rejects_unknown_values() -> None:
    with pytest.raises(BadRequest, match="不支持的协议类型"):
        normalize_text_protocol("responses")


def test_build_text_config_accepts_legacy_quoted_protocol() -> None:
    config = build_text_config(
        api_key="test-key",
        base_url="https://example.com/v1",
        model="test-model",
        protocol="'openai'",
    )

    assert config.protocol == "openai"

@pytest.mark.parametrize("protocol", ["anthropic", "messages", "responses"])
def test_removed_protocol_is_rejected(protocol):
    with pytest.raises(BadRequest):
        build_text_config(api_key="test", base_url="https://example.com/v1", model="m", protocol=protocol)


def test_analyzer_rejects_removed_protocol():
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from src.infra.llm_client import _construct

    with pytest.raises(ValueError, match="OpenAI"):
        _construct({"protocol": "messages"}, thinking_budget=0)


def test_text_config_direct_constructor_rejects_removed_protocol():
    from app.services.text_model import TextModelConfig

    with pytest.raises(BadRequest):
        TextModelConfig(api_key="test", base_url="https://example.com/v1",
                        model="m", protocol="messages")
