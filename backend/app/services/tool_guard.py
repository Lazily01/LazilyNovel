"""Agent 工具防护：FailureTracker（连续失败跳过）+ 工具调用预算。

设计（对齐 WxClaw FailureTracker + pydantic-ai UsageLimits）：
- FailureTracker：同一工具连续失败 N 次后自动降级——不再真正调用
  （ToolGuardCapability.wrap_tool_execute 直接返回降级文案），
  防烧 token / 防反复调注定失败的工具。计数按 story 维度隔离；成功后重置。
- 预算：pydantic-ai 的 UsageLimits(tool_calls_limit / request_limit)
  硬性封顶一次 agent run 的工具调用次数。
- 失败可见：工具抛异常时 on_tool_execute_error 返回带「⚠ 检索失败」的
  文案给 LLM，LLM 会如实告诉用户，而不是编造结果。

实现说明：pydantic-ai V2 的 Capability 钩子（wrap_tool_execute /
on_tool_execute_error 等）是实例方法，通过子类 override 注入。
"""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import Capability

from app.core.logging import get_logger

# 连续失败多少次后降级跳过该工具（0 = 禁用降级）
FAILURE_THRESHOLD = 3
# 降级文案（给 LLM 看，它会转述给用户）
DEGRADED_MSG = "（⚠ 该检索服务暂时不可用，请直接基于现有信息回答，或建议用户稍后重试）"
# 工具异常时的返回文案
ERROR_MSG = "（⚠ 检索失败：服务异常。请如实告知用户，不要编造结果）"

FAILURE_LIMIT = 10  # 单个工具失败计数上限，防止计数无界增长


class FailureTracker:
    """按 (story_id, tool_name) 记录连续失败次数；达到阈值后跳过执行。"""

    def __init__(self, threshold: int = FAILURE_THRESHOLD) -> None:
        self._threshold = threshold
        self._failures: dict[tuple[int | None, str], int] = defaultdict(int)
        self._lock = threading.Lock()

    def record_failure(self, story_id: int | None, tool_name: str) -> None:
        key = (story_id, tool_name)
        with self._lock:
            self._failures[key] = min(self._failures[key] + 1, FAILURE_LIMIT)

    def record_success(self, story_id: int | None, tool_name: str) -> None:
        key = (story_id, tool_name)
        with self._lock:
            self._failures.pop(key, None)

    def is_degraded(self, story_id: int | None, tool_name: str) -> bool:
        with self._lock:
            return self._failures[(story_id, tool_name)] >= self._threshold


def _story_id_of(ctx: RunContext) -> int | None:
    deps = getattr(ctx, "deps", None)
    if deps is None:
        return None
    return getattr(deps, "story_id", None)


class ToolGuardCapability(Capability):
    """给工具执行加防护的 Capability 子类：

    - wrap_tool_execute：降级检查（连续失败跳过）+ 成功后重置计数
    - on_tool_execute_error：失败计数 + 返回失败文案给 LLM
    """

    def __init__(self, tracker: "FailureTracker | None" = None) -> None:
        super().__init__()
        self._tracker = tracker or get_global_tracker()

    async def wrap_tool_execute(
        self,
        ctx: RunContext,
        *,
        call: Any,
        tool_def: Any,
        args: Any,
        handler: Any,
    ) -> Any:
        tool_name = getattr(tool_def, "name", "") or ""
        story_id = _story_id_of(ctx)
        if self._tracker.is_degraded(story_id, tool_name):
            # 降级：跳过真实调用，直接返回降级文案（防烧 token）
            return DEGRADED_MSG
        result = await handler(args)
        self._tracker.record_success(story_id, tool_name)
        return result

    async def on_tool_execute_error(
        self,
        ctx: RunContext,
        *,
        call: Any,
        tool_def: Any,
        args: Any,
        error: Exception,
    ) -> Any:
        tool_name = getattr(tool_def, "name", "") or ""
        story_id = _story_id_of(ctx)
        self._tracker.record_failure(story_id, tool_name)
        # 记录真实异常：否则所有工具失败只能看到泛泛的「检索失败」文案，无法定位
        get_logger("tool_guard").warning(
            "工具 %s 执行失败 story=%s: %r", tool_name, story_id, error, exc_info=error
        )
        # 返回错误文案给 LLM：让它如实告知用户，而不是编造
        return ERROR_MSG


# 进程级共享 tracker（默认使用；也可显式传入自定义实例）
_GLOBAL_TRACKER = FailureTracker()


def get_global_tracker() -> FailureTracker:
    return _GLOBAL_TRACKER


def make_tool_guard_capability(
    tracker: FailureTracker | None = None,
) -> ToolGuardCapability:
    """构造带工具防护的 Capability（默认进程级共享 tracker）。"""
    return ToolGuardCapability(tracker=tracker)


def build_usage_limits(
    *,
    tool_calls_limit: int = 12,
    request_limit: int = 30,
):
    """构造一次 agent run 的硬性预算（防失控烧 token）。"""
    from pydantic_ai import UsageLimits

    return UsageLimits(
        tool_calls_limit=tool_calls_limit,
        request_limit=request_limit,
    )
