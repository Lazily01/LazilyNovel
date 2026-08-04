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
        ('"anthropic"', "anthropic"),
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
