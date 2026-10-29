"""LLM 网关：profile 缓存隔离 + 首字超时快速失败。"""
from __future__ import annotations

import asyncio

import pytest

from app.exceptions import UpstreamError
from app.services import llm_gateway
from app.services.text_model import _first_token_guard


def test_profiles_are_copies():
    first = llm_gateway.profile("plan.skeleton")
    first["max_tokens"] = 1
    assert llm_gateway.profile("plan.skeleton")["max_tokens"] != 1
    with pytest.raises(ValueError):
        llm_gateway.profile("missing")


def test_plan_full_is_a_fast_skeleton():
    """长篇规划只出首批 10-12 章：关思考、限 token，后续由后台补全。"""
    full = llm_gateway.profile("plan.full")
    assert full["disable_reasoning"] is True
    assert full["max_tokens"] <= 6400
    assert full["first_token_timeout"] <= 30


@pytest.mark.asyncio
async def test_first_token_timeout_fails_fast():
    async def slow():
        await asyncio.sleep(0.2)
        yield "late"

    with pytest.raises(UpstreamError, match="首字超时"):
        async for _ in _first_token_guard(slow(), 0.01):
            pass


@pytest.mark.asyncio
async def test_first_token_guard_streams_normally():
    async def chunks():
        yield "a"
        yield "b"

    got = [chunk async for chunk in _first_token_guard(chunks(), 1.0)]
    assert got == ["a", "b"]
