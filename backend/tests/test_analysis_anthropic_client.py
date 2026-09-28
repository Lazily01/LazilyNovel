import httpx
import pytest


@pytest.mark.asyncio
async def test_anthropic_client_retries_when_reasoning_uses_entire_budget(monkeypatch):
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.infra.anthropic_client import AnthropicClient

    sent_budgets = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = __import__("json").loads(request.content)
        sent_budgets.append(payload["max_tokens"])
        if len(sent_budgets) == 1:
            return httpx.Response(
                200,
                json={
                    "content": [
                        {"type": "thinking", "thinking": "long reasoning"},
                        {"type": "text", "text": ""},
                    ],
                    "stop_reason": "max_tokens",
                    "usage": {"input_tokens": 10, "output_tokens": 6144},
                },
            )
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"suggestions": []}'}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 20},
            },
        )

    transport = httpx.MockTransport(handler)
    client = AnthropicClient("https://example.invalid", "key", "glm-test")
    monkeypatch.setattr(
        client,
        "_make_client",
        lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout),
    )

    result, usage = await client.generate(
        system="system",
        prompt="prompt",
        format={"type": "object"},
        max_tokens=4096,
    )

    assert result == {"suggestions": []}
    assert sent_budgets == [6144, 16384]
    assert usage.prompt_tokens == 20
    assert usage.completion_tokens == 6164


@pytest.mark.asyncio
async def test_anthropic_client_honors_disabled_thinking(monkeypatch):
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.infra.anthropic_client import AnthropicClient

    sent_payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_payloads.append(__import__("json").loads(request.content))
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 2, "output_tokens": 1},
            },
        )

    transport = httpx.MockTransport(handler)
    client = AnthropicClient(
        "https://example.invalid", "key", "claude-test", thinking_budget=0
    )
    monkeypatch.setattr(
        client,
        "_make_client",
        lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout),
    )

    result, _usage = await client.generate(
        system="system", prompt="prompt", max_tokens=4096
    )

    assert result == "ok"
    assert sent_payloads[0]["max_tokens"] == 4096
    assert "thinking" not in sent_payloads[0]


def test_analysis_client_rebuilds_when_thinking_budget_changes(monkeypatch):
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.db import main_app_bridge
    from src.infra import llm_client

    cfg = {
        "id": 7,
        "base_url": "https://example.invalid",
        "api_key": "key",
        "model": "claude-test",
        "protocol": "anthropic",
        "thinking_budget": 2048,
    }
    monkeypatch.setattr(
        main_app_bridge,
        "fetch_active_text_endpoint_sync",
        lambda: cfg.copy(),
    )
    llm_client.invalidate_llm_client()

    first = llm_client.get_llm_client()
    cfg["thinking_budget"] = 0
    second = llm_client.get_llm_client()

    assert first is not second
    assert first.thinking_budget == 2048
    assert second.thinking_budget == 0
    llm_client.invalidate_llm_client()


@pytest.mark.asyncio
async def test_anthropic_client_clamps_output_budget_to_cap(monkeypatch):
    """generate 的输出+思考总额不得超过端点输出上限（严格网关超限 400）。"""
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.infra.anthropic_client import AnthropicClient

    sent_payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_payloads.append(__import__("json").loads(request.content))
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 2, "output_tokens": 1},
            },
        )

    transport = httpx.MockTransport(handler)
    client = AnthropicClient(
        "https://example.invalid", "key", "glm-test",
        thinking_budget=2048, max_output_tokens=8192,
    )
    monkeypatch.setattr(
        client,
        "_make_client",
        lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout),
    )

    await client.generate(system="system", prompt="prompt", max_tokens=16384)

    assert sent_payloads[0]["max_tokens"] == 8192


@pytest.mark.asyncio
async def test_anthropic_client_retry_respects_cap(monkeypatch):
    """thinking 吃满预算的重试翻倍后同样不得突破端点输出上限。"""
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.infra.anthropic_client import AnthropicClient

    sent_budgets = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = __import__("json").loads(request.content)
        sent_budgets.append(payload["max_tokens"])
        if len(sent_budgets) == 1:
            return httpx.Response(
                200,
                json={
                    "content": [{"type": "thinking", "thinking": "long"}],
                    "stop_reason": "max_tokens",
                    "usage": {"input_tokens": 10, "output_tokens": 6144},
                },
            )
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"ok": 1}'}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 20},
            },
        )

    transport = httpx.MockTransport(handler)
    client = AnthropicClient(
        "https://example.invalid", "key", "glm-test",
        thinking_budget=2048, max_output_tokens=8192,
    )
    monkeypatch.setattr(
        client,
        "_make_client",
        lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout),
    )

    await client.generate(system="system", prompt="prompt", format={}, max_tokens=4096)

    # 首次 4096+2048=6144；重试翻倍 12288 → 钳到 8192
    assert sent_budgets == [6144, 8192]


def test_analysis_client_uses_endpoint_max_output_tokens(monkeypatch):
    """bridge 透传端点级 max_output_tokens，工厂传入客户端。"""
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.db import main_app_bridge
    from src.infra import llm_client

    cfg = {
        "id": 9,
        "base_url": "https://example.invalid",
        "api_key": "key",
        "model": "glm-test",
        "protocol": "anthropic",
        "thinking_budget": 2048,
        "max_output_tokens": 32768,
    }
    monkeypatch.setattr(
        main_app_bridge,
        "fetch_active_text_endpoint_sync",
        lambda: cfg.copy(),
    )
    llm_client.invalidate_llm_client()

    client = llm_client.get_llm_client()
    assert client.max_output_tokens == 32768
    llm_client.invalidate_llm_client()


@pytest.mark.asyncio
async def test_anthropic_client_does_not_retry_same_budget_at_cap(monkeypatch):
    """思考吃满硬上限时，同额度重试只会重复扣费。"""
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.infra import anthropic_client

    sent_budgets = []
    recorded = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_budgets.append(__import__("json").loads(request.content)["max_tokens"])
        return httpx.Response(200, json={
            "content": [{"type": "thinking", "thinking": "long"}],
            "stop_reason": "max_tokens",
            "usage": {"input_tokens": 10, "output_tokens": 2048},
        })

    client = anthropic_client.AnthropicClient(
        "https://example.invalid", "key", "glm-test",
        thinking_budget=1024, max_output_tokens=2048,
    )
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=transport, timeout=timeout))
    monkeypatch.setattr(anthropic_client, "_record_analysis_usage", lambda *args, **kwargs: recorded.append((args, kwargs)))

    with pytest.raises(anthropic_client.LLMError, match="Empty text"):
        await client.generate(system="system", prompt="prompt", max_tokens=1024)

    assert sent_budgets == [2048]
    assert recorded[0][0][2].completion_tokens == 2048
    assert recorded[0][1]["success"] is False
