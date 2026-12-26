"""新建章节（复用空章）并写入正文。"""
from __future__ import annotations

from app.core.database import SessionLocal
from shared.models.chapter import Chapter

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.exceptions import AppError, Conflict, NotFound
from app.services.blueprint_service import sync_blueprint_progress_after_commit
from app.services.conversation_turns import fence_turn_write

from ..deps import _ConvDeps
from ..textutils import _content_to_html
from ._commit import _after_write_sync, _finish_write
from app.services.chapter_status import chapter_statuses, content_status, draft_notice
from ._guard import _author_write_refusal, _hard_length_gate, _next_chapter_number

logger = get_logger("services.conversation_tools.writing")

async def create_chapter(
    ctx: RunContext[_ConvDeps],
    title: str,
    content: str,
) -> str:
    """新建一个章节并把正文写入作品。章节号自动接在现有章节之后。

    使用场景：作者要求写新章节 / 开新章 / 继续往下写时，AI 生成完正文后调用本工具落库。
    title：章节标题（不含「第N章」前缀，如「夜访墓园」）。
    content：完整章节正文（纯文本，可含换行分段）。字数必须遵守系统提示中的
    「每章字数」硬要求（本作品每章目标字数 ±200 字），禁止超长。

    重要：每个章节只创建一次。若本作品已有空白/占位章节（内容为空或「（空）」），
    正文会直接写入该章节而不是新建；若章节已存在且有正文，请改用 append_to_chapter
    追加，禁止为同一章再次调用本工具。
    """
    content = (content or "").strip()
    if not content:
        raise RuntimeError("正文为空，未创建章节。")
    from ..anchors import _bible_word_count

    target = await _bible_word_count(ctx.deps.story_id)
    try:
        from sqlalchemy.exc import IntegrityError, OperationalError

        from shared.models.story import Story, Volume
        from app.services import story_service

        with SessionLocal() as db:
            fence_turn_write(db, ctx.deps.turn_id)
            story = db.get(Story, ctx.deps.story_id)
            if not story:
                raise NotFound("作品不存在，无法创建章节。")

            saved = db.query(Chapter.id, Chapter.chapter_number, Chapter.novel_content, Chapter.content_version).filter(
                Chapter.story_id == story.id
            ).order_by(Chapter.chapter_number).all()
            for number, state in chapter_statuses(db, saved).items():
                if state == "draft":
                    return "⚠ 写入失败：" + draft_notice(number)

            # 复用空章（AI 先建占位/用户留白后写入正文）：直接填充最近的空章节，
            # 避免「先 create 占位、再 create 正文」产生空章+重复章名+正文错位。
            bottom_blank = (
                db.query(Chapter)
                .filter(
                    Chapter.story_id == story.id,
                    Chapter.content_source == "chat",
                )
                .order_by(Chapter.chapter_number.desc())
                .first()
            )
            chapter = bottom_blank if bottom_blank and content_status(bottom_blank.novel_content) == "empty" else None
            if chapter is not None and _author_write_refusal(ctx.deps, chapter.chapter_number):
                chapter = None

            if chapter is None:
                next_num = _next_chapter_number(db, story.id)
                refusal = _author_write_refusal(ctx.deps, next_num)
                if refusal:
                    return refusal
                _hard_length_gate(ctx.deps, next_num, content, target)
                volume = (
                    db.query(Volume)
                    .filter(Volume.story_id == story.id)
                    .order_by(Volume.volume_number)
                    .first()
                )
                if not volume:
                    volume = story_service.ensure_default_volume(
                        db, story.id, user_id=story.user_id
                    )

                for _ in range(3):
                    fence_turn_write(db, ctx.deps.turn_id)
                    next_num = _next_chapter_number(db, story.id)
                    refusal = _author_write_refusal(ctx.deps, next_num)
                    if refusal:
                        return refusal
                    chapter = Chapter(
                        user_id=ctx.deps.user_id,
                        story_id=story.id,
                        volume_id=volume.id,
                        chapter_number=next_num,
                        title=(title or "").strip()[:255] or f"第{next_num}章",
                        novel_content=_content_to_html(content),
                        content_source="chat",
                    )
                    db.add(chapter)
                    try:
                        db.commit()
                        ctx.deps.turn_committed_chapters.add(next_num)
                        break
                    except (IntegrityError, OperationalError) as exc:
                        db.rollback()
                        logger.warning("create_chapter 并发冲突，重试: %s", exc)
                else:
                    raise Conflict("章节创建失败（编号冲突），请稍后重试。")
                db.refresh(chapter)
                result = (
                    f"已创建第{chapter.chapter_number}章《{chapter.title}"
                    f"》（{len(content)} 字）。"
                )
            else:
                _hard_length_gate(ctx.deps, chapter.chapter_number, content, target)
                chapter.title = (title or "").strip()[:255] or chapter.title
                chapter.novel_content = _content_to_html(content)
                db.commit()
                ctx.deps.turn_committed_chapters.add(chapter.chapter_number)
                result = (
                    f"已写入第{chapter.chapter_number}章《{chapter.title}"
                    f"》（{len(content)} 字）。"
                )
            committed_chapter_number = chapter.chapter_number
        try:
            _after_write_sync(ctx, committed_chapter_number, kind="create")
        except Exception as exc:  # noqa: BLE001 正文已提交，后台事实同步失败不可误报写入失败
            logger.warning("写后事实同步调度失败 story=%s ch=%s: %s", ctx.deps.story_id, committed_chapter_number, exc)
        await sync_blueprint_progress_after_commit(ctx.deps.story_id)
        return await _finish_write(ctx, result)
    except (RuntimeError, AppError) as exc:
        logger.warning("create_chapter RuntimeError: %s", exc)
        raise
    except Exception as exc:
        logger.warning("create_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc
