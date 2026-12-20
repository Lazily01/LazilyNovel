"""P2：Tier B 按风险触发 + 每章 LLM 预算（纯逻辑，零 LLM）。

被测设计（2026-09-23 P2 定标，测试锁住语义防退化）：
- 触发与**章号取模无关**：卷末高潮章（如第 20 章）要查，平庸的第 5/10 章不查；
- 硬伤优先：机械自检还剩硬伤时必须查（这一条比关键章更早命中）；
- 作者明确要求最高优先；
- 预算共用：机械修订闭环 + 语义修复花的是同一个计数器，默认 1 次，只有字数持续改善可到 2 次。
"""
from __future__ import annotations

from app.services.chapter_contract import key_chapter_numbers
from app.services.chapter_tier_b import (
    MAX_LLM_REPAIR_CALLS_PER_CHAPTER,
    ChapterBudget,
    author_asked_for_check,
    semantic_check_reason,
)


# ─── 触发判据 ───────────────────────────────────────────────────────────

def test_skips_ordinary_chapter_without_hard_failure() -> None:
    """旧实现每次都查第 5 章；现在它既非关键章、机械自检也无硬伤 → 跳过。"""
    assert semantic_check_reason(chapter_number=5, hard_failed=0, key_chapters={1, 3}) is None


def test_triggers_on_key_chapter_that_modulo_would_miss() -> None:
    """第 20 章是卷末（关键章），旧实现 `% 5 == 0` 恰好也会查；用第 3 章（卷末，非 5 的倍数）钉住差异。"""
    reason = semantic_check_reason(chapter_number=3, hard_failed=0, key_chapters={1, 3})
    assert reason is not None and "关键章" in reason

    # 第 1 章还没有已落库前文：默认不再因为“卷首关键章”空跑一次跨章一致性复检
    assert semantic_check_reason(chapter_number=1, hard_failed=0, key_chapters={1, 3}) is None

    # 反向：同一章若不在关键章集合里，就不为「章号」付费
    assert semantic_check_reason(chapter_number=3, hard_failed=0, key_chapters={1, 2}) is None


def test_hard_failure_outranks_key_chapter_judgement() -> None:
    reason = semantic_check_reason(chapter_number=3, hard_failed=2, key_chapters={1, 3})
    assert reason is not None and "硬伤" in reason


def test_author_request_wins() -> None:
    reason = semantic_check_reason(
        chapter_number=7, hard_failed=0, key_chapters=(), author_requested=True
    )
    assert reason == "作者明确要求"


def test_author_intent_detection() -> None:
    assert author_asked_for_check("写完帮我检查一下前后有没有矛盾") is True
    assert author_asked_for_check("写10章，写完检测每章的硬性项") is True
    assert author_asked_for_check("本章要写得更紧凑") is False
    assert author_asked_for_check("") is False
    assert author_asked_for_check(None) is False


def test_explicit_continuity_requests_trigger_review_on_an_ordinary_chapter() -> None:
    for guidance in ("保持前文的人物、物件和时间地点连续性", "续写时不要吃书", "注意与前文衔接"):
        assert semantic_check_reason(
            chapter_number=5, author_requested=author_asked_for_check(guidance),
        ) == "作者明确要求"
    assert author_asked_for_check("连续写三章，保持紧凑节奏") is False


# ─── 预算 ───────────────────────────────────────────────────────────────

def test_budget_shares_counter_between_mechanical_loop_and_semantic_repair() -> None:
    b = ChapterBudget()
    assert [b.take_repair() for _ in range(3)] == [True, False, False]
    assert b.repair_calls == MAX_LLM_REPAIR_CALLS_PER_CHAPTER
    assert b.can_repair() is False


def test_progressive_length_flag_does_not_unlock_extra_automatic_rounds() -> None:
    b = ChapterBudget()
    assert b.take_repair() is True
    assert b.take_repair() is False
    assert b.take_repair(progressive_length=True) is False
    assert b.can_repair() is False


def test_budget_allows_only_one_semantic_check_per_chapter() -> None:
    b = ChapterBudget()
    assert b.take_check() is True
    assert b.take_check() is False
    assert b.can_check() is False


def test_exhausted_note_only_when_budget_used_up() -> None:
    b = ChapterBudget()
    assert b.exhausted_note() == ""
    b.take_repair()
    note = b.exhausted_note()
    assert "预算已用满" in note and "修这一章" in note


# ─── 关键章派生（蓝图 → 卷首/卷末） ──────────────────────────────────────

def test_key_chapters_are_volume_boundaries() -> None:
    bp = {
        "length_type": "long",
        "acts": [
            {
                "volumes": [
                    {"chapters": [{"number": n} for n in (1, 2, 3)]},
                    {"chapters": [{"number": n} for n in (4, 5, 6)]},
                ]
            }
        ],
    }
    assert key_chapter_numbers(bp) == frozenset({1, 3, 4, 6})


def test_key_chapters_flat_structure_treats_act_as_volume() -> None:
    """短篇/平铺结构没有卷层：把「幕」当一卷，取首末章，而不是返回空集（空集等于永远不查）。"""
    bp = {"length_type": "short", "acts": [{"chapters": [{"number": n} for n in (1, 2, 3, 4)]}]}
    assert key_chapter_numbers(bp) == frozenset({1, 4})


def test_key_chapters_empty_blueprint_is_safe() -> None:
    assert key_chapter_numbers(None) == frozenset()
    assert key_chapter_numbers({}) == frozenset()
