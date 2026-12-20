"""llm_probe 通用推理能力探测与有上限预算护栏测试。"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services import chapter_v2_pipeline as v2
from app.services import llm_probe


@pytest.mark.asyncio
async def test_probe_records_latency_budget_and_effort_support():
    async def fake_post(_client, _url, payload, _headers):
        if "thinking" in payload:
            return 200, "", {"choices": [{"message": {"content": "ok"}}]}
        if "reasoning_effort" in payload:
            return 400, "unknown parameter: reasoning_effort", None
        if "response_format" in payload:
            return 200, "", {"choices": [{"message": {"content": '{"ok": true}'}}]}
        return 200, "", {"choices": [{"message": {"content": "pong", "reasoning_content": "hmm"}}]}

    fake_get_resp = SimpleNamespace(status_code=200)
    with (
        patch.object(llm_probe, "_post", new=AsyncMock(side_effect=fake_post)),
        patch("httpx.AsyncClient.get", new=AsyncMock(return_value=fake_get_resp)),
    ):
        res = await llm_probe.probe_text_endpoint(
            base_url="https://api.example.com/v1",
            model="test-reasoning-model",
            api_key="dummy-key",
        )

    assert res["ok"] is True
    caps = res["capabilities"]
    assert caps["thinks_by_default"] is True
    assert caps["disable_thinking"] is True
    assert caps["thinking_enabled_ok"] is True
    assert caps["reasoning_budget_supported"] is True
    assert caps["reasoning_effort_supported"] is False
    assert isinstance(caps["baseline_latency_ms"], int)
    assert caps["probe_status"] == "ok"


def test_bounded_thinking_extra_prefers_effort_then_budget_never_guesses():
    assert v2._bounded_thinking_extra(
        SimpleNamespace(capabilities={"thinking_enabled_ok": True, "reasoning_budget_supported": True, "reasoning_effort_supported": True}),
        1024,
    ) == {"reasoning_effort": "low"}

    assert v2._bounded_thinking_extra(
        SimpleNamespace(capabilities={"thinking_enabled_ok": True, "reasoning_budget_supported": True}),
        1024,
    ) == {"thinking": {"type": "enabled", "budget_tokens": 1024}}

    assert v2._bounded_thinking_extra(
        SimpleNamespace(capabilities={"thinking_enabled_ok": False, "reasoning_effort_supported": True}),
        1024,
    ) == {"reasoning_effort": "low"}

    assert v2._bounded_thinking_extra(
        SimpleNamespace(capabilities={"thinking_enabled_ok": False, "reasoning_effort_supported": False}),
        1024,
    ) is None

    assert v2._bounded_thinking_extra(SimpleNamespace(capabilities={}), 1024) is None
