"""章节正文 HTML ↔ 纯文本 转换 + 字数口径 + 版本快照（全项目唯一实现）。

历史上有 3 处各自实现且行为不一致（conversation_tools 版会丢 HTML 实体、
`<br>` 不换行），统一到此，消除漂移与 bug。
"""
from __future__ import annotations

import datetime
import re

from sqlalchemy.orm import Session

from app.models.chapter_revision import ChapterRevision
from app.utils.helpers import utc_now

_ENTITY_MAP = {
    "&nbsp;": " ",
    "&lt;": "<",
    "&gt;": ">",
    "&amp;": "&",
    "&quot;": '"',
}

_TAG_RE = re.compile(r"<[^>]+>")


def html_to_text(html: str) -> str:
    """HTML → 纯文本：块级标签/`<br>` 换行，剥标签，还原常见实体。"""
    if not html:
        return ""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote|tr)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    for entity, char in _ENTITY_MAP.items():
        text = text.replace(entity, char)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def strip_html_tags(html: str | None) -> str:
    """只剥标签，不做空白/实体归一（与历史字数口径完全一致）。"""
    return _TAG_RE.sub("", html or "")


def count_content_words(html: str | None) -> int:
    """章节字数唯一口径：剥 HTML 后的字符长度。

    使用方：章节保存写 word_count 列（routers/chapters.py）、书架字数回退计算
    （story_service.serialize_story）、迁移数据回填。任何新写入路径都要用它，
    不得再各自 re.sub。
    """
    return len(strip_html_tags(html))


def is_blank_chapter(html: str | None) -> bool:
    """空章判定：剥标签后为空或仅占位（「（空）」/「-」/「无」）。

    使用方：写作守卫（不许重复写空章）、写后事实同步（不给空章抽事实，否则 LLM
    会把提示词里的 few-shot 示例当正文抽出来污染事实库）。
    放在这里是因为它和字数口径一样属于「章节正文的公共判定」，两处各自实现会漂移。
    """
    text = strip_html_tags(html).strip()
    return text in ("", "（空）", "-", "无") or len(text) <= 1


# ─── 章节版本快照（规范实现） ────────────────────────────
# 策略：同一章相邻快照内容相同则跳过；同一章两次快照间隔小于该秒数则跳过；
# 每章最多保留 REVISION_KEEP_PER_CHAPTER 条，超出裁剪最旧的。
REVISION_MIN_INTERVAL_SECONDS = 30
REVISION_KEEP_PER_CHAPTER = 100


def _as_naive_utc(dt: datetime.datetime | None) -> datetime.datetime | None:
    """统一成 naive UTC：DateTime 列（无时区）读回的是 naive 时间，utc_now() 是 aware，
    直接相减会 TypeError；PostgreSQL/SQLite 两边的列类型也不一致，统一转换最稳。"""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _revision_word_count(source: str | None) -> int:
    """快照字数口径：非空白字符数（历史行为，保持不变）。"""
    return len(strip_html_tags(source).replace(" ", "").replace("\n", ""))


def snapshot_chapter_revision(
    db: Session,
    chapter,
    source: str | None,
    throttle: bool = True,
) -> bool:
    """为章节创建内容历史快照（保存旧内容用）。返回是否真正写入了快照。

    规范入口：去重（与最新快照内容相同则跳过）→ 限频（throttle=True 时，
    距上一条快照不足 REVISION_MIN_INTERVAL_SECONDS 则跳过，避免自动保存噪音）
    → 写入 → 裁剪到每章 REVISION_KEEP_PER_CHAPTER 条上限。

    - source：要快照的正文原文（含 HTML），通常是保存前的旧内容。
    - throttle=False：跳过限频，用于恢复版本、显式「另存版本」等重要写入；
      内容去重仍然生效。
    - 只 flush 不 commit：由调用方决定事务边界。
    """
    latest = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.id.desc())
        .first()
    )
    # 去重：与最新一条快照内容完全相同 → 不重复记录
    if latest is not None and latest.novel_content == source:
        return False
    # 限频：距上一条快照不足 REVISION_MIN_INTERVAL_SECONDS → 跳过
    if throttle and latest is not None and latest.created_at is not None:
        elapsed = (_as_naive_utc(utc_now()) - _as_naive_utc(latest.created_at)).total_seconds()
        if 0 <= elapsed < REVISION_MIN_INTERVAL_SECONDS:
            return False

    db.add(ChapterRevision(
        chapter_id=chapter.id,
        novel_content=source,
        word_count=_revision_word_count(source),
    ))
    db.flush()

    # 保留上限：超出部分删除最旧的
    stale_ids = [
        row[0]
        for row in db.query(ChapterRevision.id)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.id.desc())
        .offset(REVISION_KEEP_PER_CHAPTER)
        .all()
    ]
    if stale_ids:
        db.query(ChapterRevision).filter(ChapterRevision.id.in_(stale_ids)).delete(
            synchronize_session=False
        )
    return True
