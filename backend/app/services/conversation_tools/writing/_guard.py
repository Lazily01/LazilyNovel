"""写作守卫：章节号分配、修订次数硬顶、空章判定（代码级而非提示词级）。"""
from __future__ import annotations

from shared.models.chapter import Chapter

import re
import time as _time


def _next_chapter_number(db, story_id: int) -> int:

    row = (
        db.query(Chapter.chapter_number)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number.desc())
        .first()
    )
    return (row[0] + 1) if row else 1


# ─── 修订次数硬顶（防「修→检→再修」死循环，代码级而非提示词级） ───


_REVISE_WINDOW_SEC = 600          # 滑动窗口：10 分钟
_REVISE_LIMIT_PER_CHAPTER = 3     # 同一章在窗口内最多自动修订 3 次
_REVISE_COUNTER: dict[tuple[int, int], list[float]] = {}


def _revise_allowed(story_id: int, chapter_number: int) -> bool:
    """同一章在滑动窗口内的修订次数限制。达到上限返回 False（停止打磨交作者决定）。"""
    key = (story_id, chapter_number)
    now = _time.monotonic()
    stamps = [t for t in _REVISE_COUNTER.get(key, []) if now - t < _REVISE_WINDOW_SEC]
    if len(stamps) >= _REVISE_LIMIT_PER_CHAPTER:
        return False
    stamps.append(now)
    _REVISE_COUNTER[key] = stamps
    return True


# ─── 单轮自主打磨预算（2026-09-21：治「写一章要七八轮检查重写」的金手指循环）───
#
# 提示词承诺「最多 2 轮」但代码管不到（诊断结论：真停止条件是 request_limit=16）。
# 计数器挂在 _ConvDeps 上（每轮用户消息新建）→ 天然按轮计、跨轮不累积：
# - 检查 ≤2 次/轮（check_chapter / check_appeal 合计）
# - 自主修订 ≤2 次/轮（revise_chapter）
# - 整章重写 ≤1 次/轮（rewrite_chapter）—— 重型操作单独收紧；沙盒实测发现
#   agent 会在 revise 被拒后用 rewrite 绕开（「修不动就整章重写」正是诊断里
#   预言的无闸门之路）
# 用户显式指令不受限 —— 限的是 agent 在**一轮里**自作主张的打磨次数：
# 下一轮再说「再改一次/重写」，预算是新的（作者主权 = 跨轮）。
MAX_CHECKS_PER_TURN = 2
MAX_REVISES_PER_TURN = 2
MAX_REWRITES_PER_TURN = 1

_TURN_BUDGET_FIELD = {
    "check": ("turn_checks_used", MAX_CHECKS_PER_TURN, "检查"),
    "revise": ("turn_revises_used", MAX_REVISES_PER_TURN, "自主修订"),
    "rewrite": ("turn_rewrites_used", MAX_REWRITES_PER_TURN, "整章重写"),
}


def _turn_budget_refusal(deps, kind: str) -> str | None:
    """每轮预算记账：None=放行；str=拒绝理由（工具直接返回给 agent）。

    kind: "check"（检查类工具）| "revise"（自主修订）| "rewrite"（整章重写）。
    其他值一律 ValueError —— 调用点打错字必须炸出来，不能静默滑进默认分支。
    """
    if kind not in _TURN_BUDGET_FIELD:
        raise ValueError(f"未知预算类型: {kind!r}")
    field, limit, label = _TURN_BUDGET_FIELD[kind]
    used = getattr(deps, field, 0)
    if used >= limit:
        return (
            f"本轮的{label}预算已用完（每轮上限 {limit} 次，防「修→检→再修」死循环）。"
            "请把已发现的问题如实汇总给作者，由作者决定下一步；不要自行继续打磨。"
        )
    setattr(deps, field, used + 1)
    return None


def _is_blank_chapter(content: str | None) -> bool:
    """空章判定：去标签后为空或仅占位（如「（空）」）。"""
    text = re.sub(r"<[^>]+>", "", content or "").strip()
    return text in ("", "（空）", "-", "无") or len(text) <= 1

