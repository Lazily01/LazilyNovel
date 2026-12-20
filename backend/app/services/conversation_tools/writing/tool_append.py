"""正文追加到指定章节末尾。"""
from __future__ import annotations

from app.exceptions import AppError
from app.core.database import SessionLocal
from app.services import chapter_run
from shared.models.chapter import Chapter

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.services.chapter_text import snapshot_chapter_revision
from app.services.blueprint_service import sync_blueprint_progress_after_commit
from app.services.conversation_turns import fence_turn_write

from ..deps import _ConvDeps
from ..textutils import _content_to_html
from ._commit import _after_write_sync, _finish_write

logger = get_logger("services.conversation_tools.writing")

async def append_to_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    content: str,
) -> str:
    """把正文追加到指定章节的末尾。

    使用场景：作者要求续写/补写某一章（不是开新章）时。
    chapter_number：目标章节号（从 1 开始）。
    content：要追加的正文（纯文本）。
    """
    from ._guard import _author_write_refusal

    refusal = _author_write_refusal(ctx.deps, chapter_number)
    if refusal:
        return refusal
    content = (content or "").strip()
    if not content:
        raise RuntimeError("正文为空，未写入。")
    run_id: str | None = None
    try:

        with SessionLocal() as db:
            fence_turn_write(db, ctx.deps.turn_id)
            chapter = (
                db.query(Chapter)
                .filter(
                    Chapter.story_id == ctx.deps.story_id,
                    Chapter.chapter_number == chapter_number,
                )
                .with_for_update()
                .first()
            )
            if not chapter:
                raise RuntimeError(f"作品中没有第 {chapter_number} 章。")
            run_id = chapter_run.start_run(
                ctx.deps.story_id, chapter_number, intent="append",
            )["run_id"]
            existing = (chapter.novel_content or "").rstrip()
            # 追加前快照旧内容（throttle=False：不受自动保存限频过滤），支持撤销
            snapshot_chapter_revision(db, chapter, chapter.novel_content, throttle=False)
            addition = _content_to_html(content)
            chapter.novel_content = existing + addition if existing else addition
            chapter.content_source = "chat"
            db.commit()
            ctx.deps.turn_committed_chapters.add(chapter_number)
            result = f"已追加到第{chapter_number}章（本次新增 {len(content)} 字）。"
        chapter_run.record_stage(run_id, "commit", "ok", {"chars": len(content)})
        chapter_run.finish_run(run_id, "succeeded")
        run_id = None
        try:
            _after_write_sync(ctx, chapter_number, kind="append")
        except Exception as exc:  # noqa: BLE001 正文已提交，后台事实同步失败不可误报写入失败
            logger.warning("写后事实同步调度失败 story=%s ch=%s: %s", ctx.deps.story_id, chapter_number, exc)
        await sync_blueprint_progress_after_commit(ctx.deps.story_id)
        return await _finish_write(ctx, result)
    except (RuntimeError, AppError) as exc:
        if run_id:
            chapter_run.finish_run(run_id, "failed", error=str(exc)[:500])
        raise
    except Exception as exc:
        if run_id:
            chapter_run.finish_run(run_id, "failed", error=str(exc)[:500])
        logger.warning("append_to_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc
