"""tool_guard（FailureTracker + 工具预算）测试。

用 pydantic-ai test 模型验证：
- 工具连续失败 N 次后降级跳过（不再真正执行）
- 降级文案返回给 LLM（失败对用户可见）
- usage_limits 生效（工具调用次数硬性封顶）
"""
from __future__ import annotations

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import Capability
from pydantic_ai.exceptions import UsageLimitExceeded

from app.services.tool_guard import (
    ERROR_MSG,
    DEGRADED_MSG,
    FailureTracker,
    build_usage_limits,
    make_tool_guard_capability,
)


# ── 工具：可注入失败 ──
_fail_tool = {"should_fail": True, "calls": 0}


async def _tool_flaky(ctx: RunContext) -> str:
    """一个总会失败的检索工具。"""
    _fail_tool["calls"] += 1
    if _fail_tool["should_fail"]:
        raise RuntimeError("图谱服务不可用")
    return "检索成功"


@pytest.fixture(autouse=True)
def _reset():
    _fail_tool["should_fail"] = True
    _fail_tool["calls"] = 0
    yield


@pytest.mark.asyncio
async def test_failure_tracker_counts_and_resets():
    tracker = FailureTracker(threshold=2)
    assert not tracker.is_degraded(1, "tool_x")
    tracker.record_failure(1, "tool_x")
    assert not tracker.is_degraded(1, "tool_x")
    tracker.record_failure(1, "tool_x")
    assert tracker.is_degraded(1, "tool_x")
    # 其他 story 不受影响
    assert not tracker.is_degraded(2, "tool_x")
    # 成功后重置
    tracker.record_success(1, "tool_x")
    assert not tracker.is_degraded(1, "tool_x")


@pytest.mark.asyncio
async def test_degraded_tool_not_executed():
    """连续失败达到阈值后，工具不再真正执行（降级跳过）。"""
    tracker = FailureTracker(threshold=2)
    agent = Agent(
        "test",
        output_type=str,
        capabilities=[
            Capability(tools=[_tool_flaky]),
            make_tool_guard_capability(tracker),
        ],
    )
    # 前两次：真实执行并失败（计数累积）
    for _ in range(2):
        await agent.run("查一下")
    assert _fail_tool["calls"] == 2
    # 第三次：降级跳过，不再调用真实工具
    await agent.run("查一下")
    assert _fail_tool["calls"] == 2  # 没有增加
    assert tracker.is_degraded(None, "_tool_flaky")


@pytest.mark.asyncio
async def test_usage_limits_block_excessive_tool_calls():
    """工具调用数超过预算（设为 0）→ UsageLimitExceeded。"""
    async def _tool_always(ctx: RunContext) -> str:
        return "结果"

    agent = Agent(
        "test",
        output_type=str,
        capabilities=[Capability(tools=[_tool_always])],
    )
    with pytest.raises(UsageLimitExceeded):
        await agent.run(
            "查一下",
            usage_limits=build_usage_limits(tool_calls_limit=0, request_limit=5),
        )


@pytest.mark.asyncio
async def test_error_message_visible_to_llm():
    """工具异常时 on_tool_execute_error 返回失败文案（非编造结果）。"""
    tracker = FailureTracker(threshold=99)  # 不触发降级，只验证错误文案
    agent = Agent(
        "test",
        output_type=str,
        capabilities=[
            Capability(tools=[_tool_flaky]),
            make_tool_guard_capability(tracker),
        ],
    )
    result = await agent.run("查一下")
    assert ERROR_MSG in str(result.output) or "失败" in str(result.output)


@pytest.mark.asyncio
async def test_degraded_message_visible_to_llm():
    """降级文案出现在最终回复里（LLM 转述给用户）。"""
    tracker = FailureTracker(threshold=1)
    agent = Agent(
        "test",
        output_type=str,
        capabilities=[
            Capability(tools=[_tool_flaky]),
            make_tool_guard_capability(tracker),
        ],
    )
    await agent.run("查一下")  # 第一次失败
    result = await agent.run("再查一下")  # 第二次降级
    assert DEGRADED_MSG in str(result.output)
