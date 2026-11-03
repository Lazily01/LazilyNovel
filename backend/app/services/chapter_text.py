"""章节正文 HTML ↔ 纯文本 转换 + 字数口径 + 版本快照。

历史上有 3 处各自实现且行为不一致（conversation_tools 版会丢 HTML 实体、
`<br>` 不换行），统一到此，消除漂移与 bug。

字数口径（strip_html_tags / count_content_words）物理实现已移到
shared/text_stats.py：ORM 钩子要用它，而 shared 不得反向 import app。本模块
re-export，故对调用方仍是唯一入口。
"""
from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from app.models.chapter_revision import ChapterRevision
from app.utils.helpers import utc_now

# 字数口径的实现物理位于 shared/text_stats（ORM 钩子要用它，shared 不得反向 import
# app）；此处 re-export，调用方的 import 路径保持 app.services.chapter_text 不变。
from shared.text_stats import count_content_words, strip_html_tags  # noqa: F401

def prose_text_to_html(content: str) -> str:
    """把 AI 生成的纯文本正文转成编辑器可识别的 HTML。

    全系统 novel_content 约定为 HTML（ProseMirror 渲染），编辑器段落样式为
    「首行缩进 2em」。正文按自然段组织（段间空行），一个自然段一个 <p>；
    兼容旧格式（一行一句、无空行）：按句号每 3 句聚合成段。
    """
    import html as _html_lib
    import re as _re

    raw = content or ""
    if not raw.strip():
        return "<p></p>"

    # 旧格式兜底：无空行且每行很短（一行一句）→ 按句号每 3 句聚合
    lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
    if lines and not _re.search(r"\n\s*\n", raw) and all(len(ln) <= 40 for ln in lines):
        all_sent = []
        for ln in lines:
            parts = _re.split(r"(?<=[。！？…；])", ln)
            all_sent.extend(p for p in parts if p.strip())
        if len(all_sent) > 3:
            blocks = ["".join(all_sent[i:i + 3]) for i in range(0, len(all_sent), 3)]
            return "".join(f"<p>{_html_lib.escape(b)}</p>" for b in blocks)

    # 正常：按空行分段，段内多句合并
    blocks: list[str] = []
    current: list[str] = []
    for ln in raw.split("\n"):
        stripped = ln.strip()
        if not stripped:
            if current:
                blocks.append("".join(current))
                current = []
            continue
        current.append(stripped)
    if current:
        blocks.append("".join(current))
    return "".join(f"<p>{_html_lib.escape(b)}</p>" for b in blocks)


def count_draft_words(text: str | None) -> int:
    """Count the HTML that a prose draft will actually persist as."""
    import re

    source = text or ""
    if re.search(r"</?[a-zA-Z][^>]*>", source):
        return count_content_words(source)
    return count_content_words(prose_text_to_html(source))

def html_to_text(html: str) -> str:
    """Use the same source text as analyzer, search and writing references."""
    from shared.plain_text import html_to_plain
    return html_to_plain(html)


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
    """快照字数：与正文同一口径。

    历史上这里是「非空白字符数」，于是版本历史里某个版本显示 7,950 字、切回正文
    却是 8,040 字，同一个「字」在界面上两个数。已随全项目统一（旧快照由
    backfill_word_count 一并重算），面板上不再出现两套数。
    """
    return count_content_words(source)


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
