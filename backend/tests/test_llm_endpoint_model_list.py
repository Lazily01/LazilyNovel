"""模型列表：Anthropic URL 规整与已存密钥的接收地址边界。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.routers import llm_endpoints as route


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "base_url",
    ["https://api.example.com", "https://api.example.com/v1/"],
)
async def test_anthropic_model_list_uses_one_v1(monkeypatch, base_url):
    seen: list[str] = []

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, url, **_kwargs):
            seen.append(url)
            return SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "test-model"}]})

    monkeypatch.setattr(route.httpx, "AsyncClient", FakeClient)

    result = await route._list_models(base_url, "test-key", "anthropic")

    assert result == {"ok": True, "models": ["test-model"], "count": 1}
    assert seen == ["https://api.example.com/v1/models"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("base_url", "protocol"),
    [
        ("https://other.example.com/v1", "openai"),
        ("https://api.example.com/v1", "anthropic"),
    ],
)
async def test_saved_key_is_not_reused_for_different_address_or_protocol(
    monkeypatch, base_url, protocol,
):
    endpoint = SimpleNamespace(base_url="https://api.example.com/v1", protocol="openai")
    monkeypatch.setattr(route.llm_endpoint_service, "get_owned", lambda *_args: endpoint)

    def unexpected_decode(_endpoint):
        pytest.fail("mismatched destination must not decrypt the saved key")

    async def unexpected_request(*_args):
        pytest.fail("mismatched destination must not receive the saved key")

    monkeypatch.setattr(route.llm_endpoint_service, "decode_api_key", unexpected_decode)
    monkeypatch.setattr(route, "_list_models", unexpected_request)

    result = await route.list_models(
        route.ListModelsRequest(
            base_url=base_url, endpoint_id=7, protocol=protocol,
        ),
        user=SimpleNamespace(id=1), db=object(),
    )

    assert result["ok"] is False
    assert "API Key" in result["message"]


@pytest.mark.asyncio
async def test_saved_key_can_be_reused_for_same_address_and_protocol(monkeypatch):
    endpoint = SimpleNamespace(base_url="https://api.example.com/v1", protocol="anthropic")
    monkeypatch.setattr(route.llm_endpoint_service, "get_owned", lambda *_args: endpoint)
    monkeypatch.setattr(route.llm_endpoint_service, "decode_api_key", lambda _endpoint: "test-key")
    received = []

    async def fake_list_models(base_url, api_key, protocol):
        received.append((base_url, api_key, protocol))
        return {"ok": True, "models": ["test-model"], "count": 1}

    monkeypatch.setattr(route, "_list_models", fake_list_models)

    result = await route.list_models(
        route.ListModelsRequest(
            base_url="https://api.example.com/v1/", endpoint_id=7, protocol="anthropic",
        ),
        user=SimpleNamespace(id=1), db=object(),
    )

    assert result["ok"] is True
    assert received == [("https://api.example.com/v1/", "test-key", "anthropic")]


@pytest.mark.asyncio
async def test_new_key_can_be_used_with_changed_address(monkeypatch):
    def unexpected_lookup(*_args):
        pytest.fail("explicit new key does not need the saved endpoint")

    monkeypatch.setattr(route.llm_endpoint_service, "get_owned", unexpected_lookup)
    received = []

    async def fake_list_models(base_url, api_key, protocol):
        received.append((base_url, api_key, protocol))
        return {"ok": True, "models": ["test-model"], "count": 1}

    monkeypatch.setattr(route, "_list_models", fake_list_models)

    result = await route.list_models(
        route.ListModelsRequest(
            base_url="https://other.example.com", api_key="new-test-key",
            endpoint_id=7, protocol="anthropic",
        ),
        user=SimpleNamespace(id=1), db=object(),
    )

    assert result["ok"] is True
    assert received == [("https://other.example.com", "new-test-key", "anthropic")]
