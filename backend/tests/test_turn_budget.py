"""单轮自主打磨预算测试（B1，2026-09-21）。

「写一章要七八轮检查重写」的金手指循环：提示词承诺「最多 2 轮」但代码管不到。
预算计数挂在 _ConvDeps（每轮用户消息新建）→ 按轮计、跨轮不累积。
"""
from __future__ import annotations

import pytest

from app.services.conversation_tools.deps import _ConvDeps
from app.services.conversation_tools.writing._guard import (
    MAX_CHECKS_PER_TURN,
    MAX_REVISES_PER_TURN,
    MAX_REWRITES_PER_TURN,
    _turn_budget_refusal,
)


def _deps() -> _ConvDeps:
    return _ConvDeps(story_id=1)


def test_checks_allowed_until_limit_then_refused():
    d = _deps()
    for i in range(MAX_CHECKS_PER_TURN):
        assert _turn_budget_refusal(d, "check") is None, f"第 {i+1} 次应放行"
    refusal = _turn_budget_refusal(d, "check")
    assert refusal is not None
    assert "如实汇总给作者" in refusal        # 指令是「交回作者」不是静默失败


def test_revises_have_independent_budget():
    d = _deps()
    for _ in range(MAX_REVISES_PER_TURN):
        assert _turn_budget_refusal(d, "revise") is None
    assert _turn_budget_refusal(d, "revise") is not None
    # 检查预算不被修订消耗挤占
    assert _turn_budget_refusal(d, "check") is None


def test_budget_is_per_turn_not_global():
    """新的一轮（新 deps）预算恢复 —— 限 agent 自作主张，不限作者跨轮主权。"""
    d1 = _deps()
    while _turn_budget_refusal(d1, "revise") is None:
        pass
    d2 = _deps()
    assert _turn_budget_refusal(d2, "revise") is None


def test_unknown_kind_is_rejected_loudly():
    """kind 打错字应炸出来而不是当预算放行（getattr 默认值陷阱）。"""
    d = _deps()
    with pytest.raises(ValueError):
        _turn_budget_refusal(d, "chek")


def test_rewrite_budget_closes_the_revise_detour():
    """沙盒实测：agent 在 revise 被拒后用 rewrite 绕开（「修不动就整章重写」）。

    重写 ≤1 次/轮：第 1 次放行，第 2 次拒绝；修订预算耗尽不连带封锁重写
    （它们是独立的重型操作），但重写自己也只有一发。
    """
    d = _deps()
    while _turn_budget_refusal(d, "revise") is None:
        pass
    assert _turn_budget_refusal(d, "rewrite") is None      # 修订耗尽≠重写被封
    assert _turn_budget_refusal(d, "rewrite") is not None  # 但重写只有 1 发
    assert MAX_REWRITES_PER_TURN == 1
