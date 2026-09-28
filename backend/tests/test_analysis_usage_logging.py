"""分析引擎文本调用要进入主应用统一费用账本。"""

import json
import time

import httpx
import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()
from src.infra import anthropic_client, llm_client, openai_client


def test_analysis_usage_bridge_preserves_token_counts_and_scope(monkeypatch):
    from app.services import usage_tracker

    recorded = []
    monkeypatch.setattr(usage_tracker, "record_usage", lambda **kwargs: recorded.append(kwargs))
    llm_client._record_analysis_usage(
        "anthropic", "model-a", llm_client.LlmUsage(11, 7, 18), time.monotonic() - 0.1,
    )

    assert recorded[0]["provider"] == "anthropic"
    assert recorded[0]["model"] == "model-a"
    assert (recorded[0]["prompt_tokens"], recorded[0]["completion_tokens"]) == (11, 7)
    assert recorded[0]["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_openai_compatible_generate_records_analysis_usage(monkeypatch):
    recorded = []

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
        })

    client = openai_client.OpenAICompatibleClient("https://example.invalid", "key", "model-o")
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *args, **kwargs: recorded.append((args, kwargs)))

    result, usage = await client.generate(system="system", prompt="prompt")

    assert result == "ok"
    assert usage.total_tokens == 16
    assert recorded[0][0][0:2] == ("openai", "model-o")
    assert recorded[0][0][2].completion_tokens == 4


@pytest.mark.asyncio
async def test_openai_compatible_stream_records_final_usage(monkeypatch):
    recorded = []
    chunks = [
        {"choices": [{"delta": {"content": "答"}}]},
        {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}},
    ]
    body = "\n\n".join(f"data: {json.dumps(chunk)}" for chunk in chunks) + "\n\ndata: [DONE]\n\n"
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=body))
    client = openai_client.OpenAICompatibleClient("https://example.invalid", "key", "model-o")
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *args, **kwargs: recorded.append((args, kwargs)))

    assert [token async for token in client.generate_stream("system", "prompt")] == ["答"]
    assert recorded[0][0][2].total_tokens == 15
    assert recorded[0][1]["success"] is True


@pytest.mark.asyncio
async def test_anthropic_stream_records_message_usage(monkeypatch):
    recorded = []
    chunks = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 10, "output_tokens": 0}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "答"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
    ]
    body = "\n\n".join(f"data: {json.dumps(chunk)}" for chunk in chunks) + "\n\n"
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=body))
    client = anthropic_client.AnthropicClient("https://example.invalid", "key", "model-a")
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))
    monkeypatch.setattr(anthropic_client, "_record_analysis_usage", lambda *args, **kwargs: recorded.append((args, kwargs)))

    assert [token async for token in client.generate_stream("system", "prompt")] == ["答"]
    assert (recorded[0][0][2].prompt_tokens, recorded[0][0][2].completion_tokens) == (10, 4)
    assert recorded[0][1]["success"] is True


@pytest.mark.asyncio
async def test_anthropic_stream_close_records_partial_usage(monkeypatch):
    recorded = []
    chunks = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 10, "output_tokens": 0}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "答"}},
        {"type": "message_stop"},
    ]
    body = "\n\n".join(f"data: {json.dumps(chunk)}" for chunk in chunks) + "\n\n"
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=body))
    client = anthropic_client.AnthropicClient("https://example.invalid", "key", "model-a")
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))
    monkeypatch.setattr(anthropic_client, "_record_analysis_usage", lambda *args, **kwargs: recorded.append((args, kwargs)))

    stream = client.generate_stream("system", "prompt")
    assert await anext(stream) == "答"
    await stream.aclose()

    assert recorded[0][0][2].prompt_tokens == 10
    assert recorded[0][1]["success"] is False
