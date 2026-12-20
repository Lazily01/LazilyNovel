"""LLM 端点测试连接：reranker 参数探测（推理模型兼容性提前暴露）。"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from app.routers.llm_endpoints import _test_text


class _FakeResp:
    def __init__(self, status_code: int):
        self.status_code = status_code
        self.text = "mock"

    def json(self):
        return {"choices": [{"message": {"content": '{"ok": true}'}}]}


class _FakeAsyncClient:
    """按 payload 内容返回不同状态码的 mock 客户端：

    - 普通 ping → 200
    - json_schema 探测（含 response_format）→ 200
    - reranker 探测（含 logprobs）→ 400（模拟推理模型拒绝）
    """

    def __init__(self, *, reranker_status: int = 200):
        self.reranker_status = reranker_status
        self.closed = False

    async def post(self, url: str, json: dict, headers: dict) -> _FakeResp:
        if self.closed:
            raise RuntimeError("client is closed")
        if "logprobs" in json:
            return _FakeResp(self.reranker_status)
        return _FakeResp(200)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True
        return False


@pytest.mark.asyncio
async def test_test_text_detects_reasoning_model_reranker_failure():
    """推理模型（reranker 参数返回 400）→ reranker_supported=False + 警告。"""
    with patch(
        "app.routers.llm_endpoints.httpx.AsyncClient",
        side_effect=lambda **_: _FakeAsyncClient(reranker_status=400),
    ):
        result = await _test_text(
            base_url="https://api.example.com/v1",
            model="deepseek-r1",
            api_key="sk-test",
        )
    assert result["ok"] is True
    assert result["reranker_supported"] is False
    assert result["warning"] is not None
    assert "重排序" in result["warning"]


@pytest.mark.asyncio
async def test_test_text_passes_reranker_probe_for_normal_model():
    """普通模型（reranker 参数返回 200）→ reranker_supported=True，无警告。"""
    with patch(
        "app.routers.llm_endpoints.httpx.AsyncClient",
        side_effect=lambda **_: _FakeAsyncClient(reranker_status=200),
    ):
        result = await _test_text(
            base_url="https://api.example.com/v1",
            model="deepseek-chat",
            api_key="sk-test",
        )
    assert result["ok"] is True
    assert result["reranker_supported"] is True
    assert result["warning"] is None


@pytest.mark.asyncio
async def test_test_text_reranker_probe_exception_sets_false():
    """reranker 探测请求异常 → reranker_supported=False + 警告（不崩溃）。"""

    class _ExplodingClient(_FakeAsyncClient):
        async def post(self, url, json, headers):
            if "logprobs" in json:
                raise RuntimeError("connection reset")
            return _FakeResp(200)

    with patch(
        "app.routers.llm_endpoints.httpx.AsyncClient",
        side_effect=lambda **_: _ExplodingClient(),
    ):
        result = await _test_text(
            base_url="https://api.example.com/v1",
            model="some-model",
            api_key="sk-test",
        )
    assert result["ok"] is True
    assert result["reranker_supported"] is False
    assert "重排序" in result["warning"]
