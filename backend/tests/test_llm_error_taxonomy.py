"""错误分类学与 SSE 错误事件契约测试。

背景回归：网关 SensitiveContentDetected 400 曾被误判为「不支持 thinking」
剥参重试两次，用户看到的是「概要解析失败」而非真实原因。
"""
import json

import httpx
import pytest

from shared.llm.errors import (
    LLMAuthError,
    LLMContentBlocked,
    LLMInvalidParams,
    LLMQuotaError,
    classify_upstream_failure,
    is_thinking_param_rejection,
)


# ─── 分类 ────────────────────────────────────────────


def test_classify_sensitive_content():
    body = json.dumps({
        "error": {"code": "SensitiveContentDetected",
                  "message": "The request failed because the input may contain sensitive information."},
    })
    err = classify_upstream_failure(400, body)
    assert isinstance(err, LLMContentBlocked)
    assert "敏感" in err.user_message or "审核" in err.user_message


def test_classify_auth_quota_and_invalid_params():
    assert isinstance(classify_upstream_failure(401, '{}'), LLMAuthError)
    quota = classify_upstream_failure(400, json.dumps(
        {"error": {"code": "1113", "message": "余额不足，请充值后重试。"}}))
    assert isinstance(quota, LLMQuotaError)
    invalid = classify_upstream_failure(400, json.dumps(
        {"error": {"code": "InvalidParameter",
                   "message": "The parameter `max_tokens` specified in the request is not valid"}}))
    assert isinstance(invalid, LLMInvalidParams)


def test_thinking_rejection_detection():
    assert is_thinking_param_rejection('{"error":{"message":"thinking is not supported here"}}')
    assert is_thinking_param_rejection('{"error":{"message":"Unknown parameter: thinking"}}')
    assert not is_thinking_param_rejection('{"error":{"code":"SensitiveContentDetected"}}')
    assert not is_thinking_param_rejection('{"error":{"message":"max_tokens too large"}}')


# ─── text_model：敏感词 400 不再剥参重试 ────────────────


@pytest.mark.asyncio
async def test_anthropic_stream_content_blocked_raises_without_retry(monkeypatch):
    """内容审核 400 必须 0 次重试直接抛人话错误（回归 2026-09 误判事故）。"""
    from app.services import text_model

    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            400,
            json={"error": {"code": "SensitiveContentDetected",
                            "message": "input may contain sensitive information"}},
        )

    cfg = text_model.TextModelConfig(
        api_key="k", base_url="https://example.invalid", model="m", protocol="anthropic",
    )
    payload = {"model": "m", "messages": [{"role": "user", "content": "x"}],
               "thinking": {"type": "enabled", "budget_tokens": 2048}, "max_tokens": 8000}
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        text_model.httpx, "AsyncClient",
        lambda *a, **kw: real_client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(text_model.UpstreamError) as ei:
        async for _ in text_model._stream_anthropic_messages(payload, cfg):
            pass

    assert calls["n"] == 1, "内容审核 400 不应触发任何重试"
    assert "敏感" in str(ei.value) or "审核" in str(ei.value)


@pytest.mark.asyncio
async def test_anthropic_stream_thinking_rejection_still_retries(monkeypatch):
    """thinking 参数被拒时保留剥参重试行为（既有兼容）。"""
    from app.services import text_model

    attempts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        attempts.append(body)
        if "thinking" in body:
            return httpx.Response(400, json={"error": {"message": "Unknown parameter: thinking"}})
        sse = (
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"ok"}}\n\n'
            'data: {"type":"message_stop"}\n\n'
        )
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    cfg = text_model.TextModelConfig(
        api_key="k", base_url="https://example.invalid", model="m", protocol="anthropic",
    )
    payload = {"model": "m", "messages": [{"role": "user", "content": "x"}],
               "thinking": {"type": "enabled", "budget_tokens": 2048}, "max_tokens": 8000}
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        text_model.httpx, "AsyncClient",
        lambda *a, **kw: real_client(transport=httpx.MockTransport(handler)),
    )

    chunks = [c async for c in text_model._stream_anthropic_messages(payload, cfg)]
    assert chunks == ["ok"]
    assert len(attempts) == 2 and "thinking" not in attempts[-1]


# ─── safe_sse：异常 → error 事件契约 ───────────────────


@pytest.mark.asyncio
async def test_safe_sse_converts_upstream_error_to_error_event():
    from app.routers._sse import safe_sse, sse_event
    from app.exceptions import UpstreamError

    async def bad():
        yield sse_event("delta", "部分内容")
        raise UpstreamError("上游内容审核拦截了本次请求")

    events = [ev async for ev in safe_sse(bad())]
    assert events[0]["event"] == "delta"
    assert events[-1]["event"] == "error"
    data = json.loads(events[-1]["data"])
    assert "审核" in data["error"]
