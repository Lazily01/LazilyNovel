"""整体重写已有章节（旧内容入版本历史可恢复）。"""
from __future__ import annotations
import re

from app.exceptions import AppError, BadRequest, Conflict
from app.core.database import SessionLocal
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.text_stats import count_content_words

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.models.task_model import TASK_CHECK
from app.services.chapter_contract import word_range_bounds
from app.services import chapter_run
from app.services.blueprint_service import sync_blueprint_progress_after_commit
from app.services.chapter_text import snapshot_chapter_revision
from app.services.conversation_turns import fence_turn_write
from app.services.final_chapter_review import review_final_chapter
from app.services.outline_service import parse_outline
from app.services.usage_tracker import usage_purpose

from ..anchors import _bible_word_count
from ..deps import _ConvDeps
from ..textutils import _content_to_html, _leaf_texts, _split_chapter_node
from ._commit import _after_write_sync, _finish_write
from ._guard import _author_write_refusal, _post_write_revise_refusal, _turn_budget_refusal

logger = get_logger("services.conversation_tools.writing")


def _requested_word_range(message: str) -> tuple[int, int] | None:
    """只识别作者明确写出的 N—M 字范围；其他数字不猜作字数。"""
    match = re.search(r"(?<!\d)(\d{2,6})\s*(?:[-–—~～]|至|到)\s*(\d{2,6})\s*(?:个)?字", message or "")
    if not match:
        return None
    lo, hi = int(match.group(1)), int(match.group(2))
    if lo <= 0 or lo > hi:
        raise BadRequest("要求的字数范围无效，请提供从小到大的字数区间。")
    return lo, hi


async def rewrite_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    content: str,
    base_version: int,
    title: str = "",
) -> str:
    """整体重写一个已有章节的正文（覆盖原内容，旧内容存入版本历史可恢复）。

    使用场景：作者明确要求整体重写某章。必须先在本轮用 search_chapter_content
    指定章号读取完整原文（不传 keyword、tail=False）；片段或截断长章不能整章覆盖。
    chapter_number：目标章节号（从 1 开始）。
    content：重写后的完整章节正文（纯文本）。
    base_version：读取工具返回的「正文版本」，必填；过期版本会拒绝覆盖。
    title：可选，新章节标题；不传则保留原标题。
    """
    refusal = _author_write_refusal(ctx.deps, chapter_number)
    if refusal:
        return refusal
    message = str(getattr(ctx.deps, "user_message", "") or "")
    local_only = any(word in message for word in (
        "局部修订", "局部修改", "只改", "只修改", "仅修改", "仅改",
        "不要整章重写", "不要重写", "增量打磨", "保留原段",
    ))
    explicit_whole = any(word in message for word in (
        "请整体重写", "请重写整章", "直接整章重写", "完全重写整章",
    ))
    if local_only and not explicit_whole:
        return (
            "⚠ 重写失败：作者要求局部修改并明确不要整章重写；"
            "请调用 revise_chapter 生成段落补丁，正文未修改。"
        )
    post_write = _post_write_revise_refusal(ctx.deps, chapter_number)
    if post_write:
        return post_write
    content = (content or "").strip()
    if not content:
        raise RuntimeError("正文为空，未写入。")
    run_id: str | None = None
    try:
        chapter_html = _content_to_html(content)
        word_count = count_content_words(chapter_html)
        try:
            requested_bounds = _requested_word_range(ctx.deps.user_message)
        except BadRequest:
            return "⚠ 重写失败：作者指定的字数范围无效，正文未写入；请先核实范围。"
        length_note = ""
        if requested_bounds is None:
            target = await _bible_word_count(ctx.deps.story_id)
            story_bounds = word_range_bounds(target) if target else None
            if story_bounds and not story_bounds[0] <= word_count <= story_bounds[1]:
                length_note = (
                    f"；字数偏离作品目标 {story_bounds[0]}～{story_bounds[1]} 字"
                    "（作者本轮未指定字数范围，未阻断修订）"
                )
        if requested_bounds and not requested_bounds[0] <= word_count <= requested_bounds[1]:
            # 返回带 ⚠/失败 的业务拒绝：stream_agent 会把工具事件标为 failed，
            # 不会被会话路由当成写入成功，也不会经 tool_guard 泛化成“服务异常”。
            return (
                f"⚠ 重写失败：候选正文 {word_count} 字，要求 {requested_bounds[0]}～{requested_bounds[1]} 字；未写入，"
                "本轮完整读取回执和正文版本仍有效，请调整稿件后用相同 base_version 重试。"
            )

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
            receipt = ctx.deps.chapter_read_receipts.get((ctx.deps.story_id, chapter_number))
            if receipt is None:
                raise RuntimeError(
                    "整章重写前，先用 search_chapter_content 指定章号读取完整正文；"
                    "长章或片段不可整章覆盖，请改用定向修订。"
                )
            if base_version != receipt[1]:
                raise RuntimeError("正文版本回执不匹配，请使用本轮完整读取返回的 base_version。")
            if chapter.id != receipt[0] or chapter.content_version != base_version:
                raise Conflict(
                    "这一章在读取后已被修改或重建，迟到的整章重写未覆盖新稿",
                    detail={"current_version": chapter.content_version},
                )
            story = db.get(Story, ctx.deps.story_id)
            leaves = _leaf_texts(parse_outline(story.plots)) if story else []
            is_final = bool(leaves) and chapter_number == len(leaves)
            summary = _split_chapter_node(leaves[-1])[1] if is_final else ""
            premise = (story.description or "") if story else ""
            # 只在所有预落库校验通过后领单轮额度；超长/旧版本未写入可直接调整重试。
            refusal = _turn_budget_refusal(ctx.deps, "rewrite")
            if refusal:
                return refusal
            run_id = chapter_run.start_run(
                ctx.deps.story_id, chapter_number, intent="rewrite",
            )["run_id"]
            chapter_run.record_stage(run_id, "draft", "ready", {"chars": len(content)})
            # 覆盖前快照旧内容（throttle=False：不受自动保存限频过滤），支持撤销
            snapshot_chapter_revision(db, chapter, chapter.novel_content, throttle=False)
            chapter.novel_content = chapter_html
            if (title or "").strip():
                chapter.title = title.strip()[:255]
            chapter.content_source = "chat"
            db.commit()
            ctx.deps.turn_committed_chapters.add(chapter_number)
            ctx.deps.chapter_read_receipts.pop((ctx.deps.story_id, chapter_number), None)
            chapter_title = chapter.title
        chapter_run.record_stage(run_id, "commit", "ok")
        chapter_run.finish_run(run_id, "succeeded")
        run_id = None
        # 与新写/增量修订走同一写后入口：立即失效缓存并安排新版正文事实重抽。
        try:
            _after_write_sync(ctx, chapter_number, kind="rewrite")
        except Exception as exc:  # noqa: BLE001 正文已提交，后台事实同步失败不可误报写入失败
            logger.warning("写后事实同步调度失败 story=%s ch=%s: %s", ctx.deps.story_id, chapter_number, exc)
        await sync_blueprint_progress_after_commit(ctx.deps.story_id)

        # 只对已成功入库的终章审查；拒绝、CAS 冲突和预算耗尽均不会白跑模型。
        final_note = ""
        if is_final:
            try:
                with usage_purpose("check"):
                    review = await review_final_chapter(
                        summary, content, ctx.deps.cfg_for(TASK_CHECK) or ctx.deps.cfg,
                        premise=premise,
                    )
                final_note = (
                    "；终章目标有原文证据（仍待人工复核），全书闭环待核"
                    if review.confirmed else f"；{review.receipt()}，全书闭环待核"
                )
            except Exception as exc:  # noqa: BLE001 审查异常不能冒充终章通过
                logger.warning("整章重写终章审查失败 story=%s ch=%s: %s", ctx.deps.story_id, chapter_number, exc or type(exc).__name__)
                final_note = "；终章目标未证实/待复核（审查失败），全书闭环待核"
        result = f"已重写第{chapter_number}章《{chapter_title}》（{word_count} 字{length_note}{final_note}）。"
        return await _finish_write(ctx, result)
    except (RuntimeError, AppError) as exc:
        if run_id:
            chapter_run.finish_run(run_id, "failed", error=str(exc)[:500])
        raise
    except Exception as exc:
        if run_id:
            chapter_run.finish_run(run_id, "failed", error=str(exc)[:500])
        logger.warning("rewrite_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


# 节拍卡缓存：plan_chapter 现场规划后 write_chapter 复用，避免双倍 LLM 成本
