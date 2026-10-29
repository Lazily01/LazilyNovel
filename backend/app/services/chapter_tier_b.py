"""Tier B（LLM 语义一致性检查）的触发判据与每章预算 —— 决策全零成本。

## 为什么改

旧触发是 `chapter_number == 1 or chapter_number % 5 == 0`：按**序号**花钱，
与风险无关 —— 卷末高潮章（比如第 20 章）不查，平庸的第 5/10 章每次都查。
Tier B 是写章链路里最贵的一环（判官 LLM + 可能触发一次修复 LLM），
所以改成按风险触发，并把「一章最多花几次」写成显式预算。

## 触发（任一命中；`semantic_check_reason` 返回原因，命中即查）

1. 作者明确要求（提示词里点到一致性/连贯，或显式入口）；
2. Tier A 机械自检还剩**硬伤**未修 —— 已经出问题了才值得再花一次判断；
3. 关键章：卷首/卷末（剧情落点最重，后面几章都建在它上面）。

## 预算（超预算不报错，停在报告态）

一章最多 1 次语义检查、通常 2 次 LLM 修复调用；仅当超长稿的上一轮
确实向目标区间靠近时，可再给第 3 次压缩。后者与机械修订闭环**共用**
同一个计数器 —— 上限仍有界，不会无底洞。
超预算时剩下的问题如实列给作者，由「修这一章」入口按需再修。
"""
from __future__ import annotations

from dataclasses import dataclass

# 每章上限（改这里等于改成本模型，注释里说明依据）
MAX_SEMANTIC_CHECKS_PER_CHAPTER = 1
MAX_LLM_REPAIR_CALLS_PER_CHAPTER = 2  # 机械修订闭环 + 语义修复共用一个计数器
MAX_PROGRESSIVE_LENGTH_REPAIRS = 3


@dataclass
class ChapterBudget:
    """一章的 LLM 修复/检查额度（调用方可读可写，用于对外汇报花了多少）。

    ``run_id`` 存在时，每次扣减还会原子写进 chapter_runs.budget；进程重启/换
    worker 后同一章的预算仍然有效，不会因为内存丢失而重新获得一轮。
    """

    repair_calls: int = 0
    semantic_checks: int = 0
    run_id: str | None = None

    def can_repair(self, *, progressive_length: bool = False) -> bool:
        limit = MAX_PROGRESSIVE_LENGTH_REPAIRS if progressive_length else MAX_LLM_REPAIR_CALLS_PER_CHAPTER
        return self.repair_calls < limit

    def take_repair(self, *, progressive_length: bool = False) -> bool:
        """拿到一次修复额度返回 True；已用满返回 False（调用方据此停止修、转报告）。"""
        if not self.can_repair(progressive_length=progressive_length):
            return False
        if self.run_id:
            from app.services import chapter_run

            if not chapter_run.take_budget(
                self.run_id, "revise", max_key="max_revises", count_key="revises",
            ):
                return False
        self.repair_calls += 1
        return True

    def can_check(self) -> bool:
        return self.semantic_checks < MAX_SEMANTIC_CHECKS_PER_CHAPTER

    def take_check(self) -> bool:
        if not self.can_check():
            return False
        if self.run_id:
            from app.services import chapter_run

            if not chapter_run.take_budget(
                self.run_id, "check", max_key="max_checks", count_key="checks",
            ):
                return False
        self.semantic_checks += 1
        return True

    def exhausted_note(self) -> str:
        """给作者看的一句话（没超预算时为空串，不污染写章结果）。"""
        if self.can_repair():
            return ""
        return "；自动修复预算已用满（通常每章 2 次，字数持续改善时最多 3 次），剩余问题未再自动修，可点「修这一章」处理"


def semantic_check_reason(
    *,
    chapter_number: int,
    hard_failed: int = 0,
    key_chapters: frozenset[int] | set[int] | tuple[int, ...] = (),
    author_requested: bool = False,
) -> str | None:
    """要不要跑 Tier B（返回原因字符串；None = 跳过）。纯函数，零 LLM。"""
    if author_requested:
        return "作者明确要求"
    if hard_failed > 0:
        return f"机械自检还剩 {hard_failed} 项硬伤未修"
    if chapter_number in set(key_chapters):
        return f"关键章（第 {chapter_number} 章属卷首/卷末）"
    return None


# 作者在写章指令里点到「验一致性」的常见说法。宁可多认几个词：认出来只是多花一次
# 检查（作者本来就要的），漏认才是「作者要了没给」。
_CHECK_WORDS = (
    "一致性", "连贯", "自相矛盾", "前后矛盾", "矛盾", "有没有错", "检查一下",
    "核对", "把关", "审查", "别写崩", "有没有问题", "连续性", "吃书",
    "前后衔接", "前文衔接", "承接前文",
)


def author_asked_for_check(guidance: str | None) -> bool:
    """作者的写章指令里是否明确要求检查一致性。纯函数，零 LLM。"""
    text = (guidance or "").strip()
    if not text:
        return False
    return any(w in text for w in _CHECK_WORDS)
