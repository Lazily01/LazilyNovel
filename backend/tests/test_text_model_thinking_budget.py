from collections.abc import AsyncGenerator

import pytest

from app.services import text_model


def _anthropic_config(*, thinking_budget: int = 2048, **kwargs) -> text_model.TextModelConfig:
    return text_model.TextModelConfig(
        api_key="test-key",
        base_url="https://example.invalid",
        model="glm-test",
        protocol="anthropic",
        thinking_budget=thinking_budget,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_complete_chat_keeps_output_budget_separate_from_thinking(monkeypatch):
    captured = {}

    async def fake_complete(payload, _cfg, *, timeout):
        captured.update(payload)
        return "ok"

    monkeypatch.setattr(text_model, "_complete_with_payload", fake_complete)

    result = await text_model.complete_chat(
        [{"role": "user", "content": "hello"}],
        _anthropic_config(thinking_budget=2048),
        max_tokens=800,
    )

    assert result == "ok"
    assert captured["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert captured["max_tokens"] == 2848


@pytest.mark.asyncio
async def test_stream_with_system_keeps_output_budget_separate_from_thinking(monkeypatch):
    captured = {}

    async def fake_stream(payload, _cfg, *, timeout) -> AsyncGenerator[str, None]:
        captured.update(payload)
        yield "ok"

    monkeypatch.setattr(text_model, "_stream_chat_completions", fake_stream)

    chunks = [
        chunk
        async for chunk in text_model.stream_with_system(
            [{"role": "user", "content": "hello"}],
            _anthropic_config(thinking_budget=1024),
            system_prompt="system",
            max_tokens=600,
        )
    ]

    assert chunks == ["ok"]
    assert captured["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    assert captured["max_tokens"] == 1624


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


@pytest.mark.asyncio
async def test_complete_chat_clamps_thinking_plus_output_to_cap(monkeypatch):
    """回归：anthropic 协议 262144 + thinking 2048 = 264192 超上限被 400 拒绝。"""
    captured = {}

    async def fake_complete(payload, _cfg, *, timeout):
        captured.update(payload)
        return "ok"

    monkeypatch.setattr(text_model, "_complete_with_payload", fake_complete)

    await text_model.complete_chat(
        [{"role": "user", "content": "hello"}],
        _anthropic_config(thinking_budget=2048),
        max_tokens=262144,
    )

    # 264192 被钳制到全局兜底上限
    assert captured["max_tokens"] == text_model._DEFAULT_MAX_OUTPUT_TOKENS_CAP
    assert captured["thinking"] == {"type": "enabled", "budget_tokens": 2048}


@pytest.mark.asyncio
async def test_complete_chat_respects_endpoint_output_cap(monkeypatch):
    captured = {}

    async def fake_complete(payload, _cfg, *, timeout):
        captured.update(payload)
        return "ok"

    monkeypatch.setattr(text_model, "_complete_with_payload", fake_complete)

    await text_model.complete_chat(
        [{"role": "user", "content": "hello"}],
        _anthropic_config(thinking_budget=2048, max_output_tokens=32768),
        max_tokens=262144,
    )

    assert captured["max_tokens"] == 32768


@pytest.mark.asyncio
async def test_stream_anthropic_clamps_converted_body(monkeypatch):
    """出口钳制兜底：chat_stream 等不经 thinking 相加的调用点也要被钳住。"""
    captured = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        async def aread(self):
            return b""

        async def aiter_lines(self):
            yield 'data: {"choices": [{"delta": {"content": "ok"}}]}'
            yield "data: [DONE]"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        def stream(self, method, url, json=None, headers=None):
            captured.update(json or {})
            return FakeResponse()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(text_model.httpx, "AsyncClient", FakeAsyncClient)

    cfg = _openai_config(max_output_tokens=4096)
    payload = {"model": "glm-test", "messages": [], "stream": True, "max_tokens": 262144}
    chunks = [chunk async for chunk in text_model._stream_chat_completions(payload, cfg)]

    assert chunks == ["ok"]
    assert captured["max_tokens"] == 4096
