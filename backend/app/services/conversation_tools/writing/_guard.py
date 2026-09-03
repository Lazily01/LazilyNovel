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


def _is_blank_chapter(content: str | None) -> bool:
    """空章判定：去标签后为空或仅占位（如「（空）」）。"""
    text = re.sub(r"<[^>]+>", "", content or "").strip()
    return text in ("", "（空）", "-", "无") or len(text) <= 1

