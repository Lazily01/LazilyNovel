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
    MAX_AUDIT_READS_PER_TURN,
    MAX_CROSS_CHAPTER_EDIT_READS_PER_TURN,
    MAX_READS_PER_TURN,
    _post_write_revise_refusal,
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


def test_explicit_cross_chapter_audit_can_read_multiple_chapters():
    d = _deps()
    d.user_message = "只读不改，请对照第1章和第4章的车票原句"
    for _ in range(MAX_AUDIT_READS_PER_TURN):
        assert _turn_budget_refusal(d, "read") is None
    assert _turn_budget_refusal(d, "read") is not None


def test_ordinary_writing_still_has_one_read_budget():
    d = _deps()
    d.user_message = "请写第5章，先看看上一章结尾"
    for _ in range(MAX_READS_PER_TURN):
        assert _turn_budget_refusal(d, "read") is None
    assert _turn_budget_refusal(d, "read") is not None


def test_explicit_cross_chapter_revision_can_read_target_and_two_prior_chapters():
    d = _deps()
    # QA131 会话129 turn21 的实际意图：目标章与两章前文同轮并发读取。
    d.user_message = "请先完整读取第3章正文、章纲和前两章必要事实，再仅修订第3章，不新建章节。"
    for _ in range(MAX_CROSS_CHAPTER_EDIT_READS_PER_TURN):
        assert _turn_budget_refusal(d, "read") is None
    refusal = _turn_budget_refusal(d, "read")
    assert refusal is not None
    assert f"上限 {MAX_CROSS_CHAPTER_EDIT_READS_PER_TURN} 次" in refusal
    assert d.turn_reads_used == MAX_CROSS_CHAPTER_EDIT_READS_PER_TURN
    assert _turn_budget_refusal(d, "revise") is None
    assert _turn_budget_refusal(d, "check") is None


def test_revising_one_chapter_does_not_unlock_multi_chapter_reading():
    d = _deps()
    d.user_message = "请修订第3章，先看一下本章原稿。"
    assert _turn_budget_refusal(d, "read") is None
    assert _turn_budget_refusal(d, "read") is not None
def test_approximate_word_target_ignores_quoted_or_previous_prose_counts():
    from app.services.conversation_tools.writing._guard import _requested_word_target

    assert _requested_word_target("请写第3章，约1800字。") == 1800
    assert _requested_word_target("写10章，每章1800到2200个中文字。") == 2000
    assert _requested_word_target("请写第3章，1800～2200字。") == 2000
    assert _requested_word_target("请写第3章，上一章原文约2800字。") is None
    assert _requested_word_target('请写第3章，角色说“约2800字”。') is None
    assert _requested_word_target("请写第3章，1800字左右。") == 1800


def test_post_write_auto_revise_is_refused_without_author_edit_intent():
    """写完这一章后，agent 不能再自动 revise/rewrite —— 内置流水线已经修过。"""
    d = _deps()
    d.user_message = "写第2章"
    d.turn_written_chapters = [2]

    refusal = _post_write_revise_refusal(d, 2)
    assert refusal is not None
    assert "内置流水线" in refusal
    # 没写过的章节不受影响
    assert _post_write_revise_refusal(d, 1) is None


def test_post_write_revise_allowed_when_author_asks_for_an_edit():
    """作者同一轮明确要求改稿时，不能把作者主权一起挡掉。"""
    d = _deps()
    d.user_message = "写第2章，写完再帮我改一遍"
    d.turn_written_chapters = [2]

    assert _post_write_revise_refusal(d, 2) is None
