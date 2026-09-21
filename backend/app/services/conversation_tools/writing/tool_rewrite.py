"""整体重写已有章节（旧内容入版本历史可恢复）。"""
from __future__ import annotations

from app.exceptions import AppError
from app.core.database import SessionLocal
from shared.models.chapter import Chapter

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.services.chapter_text import snapshot_chapter_revision

from ..deps import _ConvDeps
from ..textutils import _content_to_html
from ._commit import _finish_write
from ._guard import _turn_budget_refusal

logger = get_logger("services.conversation_tools.writing")

async def rewrite_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    content: str,
    title: str = "",
) -> str:
    """整体重写一个已有章节的正文（覆盖原内容，旧内容存入版本历史可恢复）。

    使用场景：作者要求修改/重写某一章时。重写前建议先用 search_chapter_content 读原文。
    chapter_number：目标章节号（从 1 开始）。
    content：重写后的完整章节正文（纯文本）。
    title：可选，新章节标题；不传则保留原标题。
    """
    # 重写也进单轮预算（≤1 次/轮）：否则「修订被拒 → 换 rewrite 绕开」就是
    # 无闸门的路（2026-09-21 沙盒实测真实发生：agent 被拒后原话「改用受控的
    # 整体重写」。作者主权不受影响——下一轮再说「重写」预算是新的）。
    refusal = _turn_budget_refusal(ctx.deps, "rewrite")
    if refusal:
        return refusal
    content = (content or "").strip()
    if not content:
        raise RuntimeError("正文为空，未写入。")
    try:

        with SessionLocal() as db:
            chapter = (
                db.query(Chapter)
                .filter(
                    Chapter.story_id == ctx.deps.story_id,
                    Chapter.chapter_number == chapter_number,
                )
                .first()
            )
            if not chapter:
                raise RuntimeError(f"作品中没有第 {chapter_number} 章。")
            # 覆盖前快照旧内容（throttle=False：不受自动保存限频过滤），支持撤销
            snapshot_chapter_revision(db, chapter, chapter.novel_content, throttle=False)
            chapter.novel_content = _content_to_html(content)
            if (title or "").strip():
                chapter.title = title.strip()[:255]
            if not chapter.content_source:
                chapter.content_source = "chat"
            db.commit()
            result = f"已重写第{chapter_number}章《{chapter.title}》（{len(content)} 字）。"
        return await _finish_write(ctx, result)
    except (RuntimeError, AppError):
        raise
    except Exception as exc:
        logger.warning("rewrite_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


# 节拍卡缓存：plan_chapter 现场规划后 write_chapter 复用，避免双倍 LLM 成本

