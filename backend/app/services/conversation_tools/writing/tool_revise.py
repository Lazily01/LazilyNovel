"""增量修订：在上稿基础上按作者意见局部打磨。"""
from __future__ import annotations

from app.core.database import SessionLocal
from app.models.chapter_revision import ChapterRevision
from app.services import chapter_run
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.text_stats import count_content_words

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.exceptions import AppError, BadRequest, UpstreamError
from app.models.task_model import TASK_REVISE

from ..deps import _ConvDeps
from ..textutils import _content_to_html, _html_to_text
from ._commit import _after_write_sync, _commit_chapter_html
from ._guard import (
    _author_write_refusal,
    _hard_length_gate,
    _post_write_revise_refusal,
    _requested_word_target,
    _revise_allowed,
    _turn_budget_refusal,
)

logger = get_logger("services.conversation_tools.writing")

async def revise_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    feedback: str,
) -> str:
    """在上稿基础上做增量打磨（按作者意见局部修改，不推翻剧情结构）。

    使用场景：作者对已写章节提出修改意见（「这版太素了，再狠一点」「节奏慢」），
    或自检发现问题后需要局部修复——比整章重写便宜且不破坏已有好段落。
    chapter_number：目标章节号（从 1 开始）。
    feedback：作者的修改意见或检查结果要点（自然语言，可多条）。
    """
    refusal = _author_write_refusal(ctx.deps, chapter_number)
    if refusal:
        return refusal
    post_write = _post_write_revise_refusal(ctx.deps, chapter_number)
    if post_write:
        return post_write
    per_turn = _turn_budget_refusal(ctx.deps, "revise")
    if per_turn:
        return per_turn
    if not _revise_allowed(ctx.deps.story_id, chapter_number):
        raise BadRequest(
            "本章自动修订次数已达上限（防「修→检→再修」死循环）。"
            "请停止打磨，把剩余问题如实报告给作者，由作者决定是否继续。"
        )
    cfg = ctx.deps.cfg_for(TASK_REVISE)
    if cfg is None:
        raise UpstreamError("写作引擎不可用：缺少模型配置")
    feedback = (feedback or "").strip()
    if not feedback:
        raise BadRequest("请提供修改意见")
    run_id: str | None = None
    try:
        from app.services.chapter_writer import revise_with_feedback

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
            old = _html_to_text(chapter.novel_content or "")
            if not old.strip():
                raise RuntimeError(f"第{chapter_number}章还没有正文，无法修订。")
            title = chapter.title or f"第{chapter_number}章"
            content_version = chapter.content_version

        from ._context import _load_chapter_context
        info = await _load_chapter_context(ctx, chapter_number)
        run_id = chapter_run.start_run(
            ctx.deps.story_id, chapter_number, intent="revise",
            canon_version=info.get("canon_version"),
        )["run_id"]
        chapter_run.record_stage(run_id, "context", "ok")
        previous_source = info.get("prev_source_excerpt") or ""
        continuity_context = (
            (f"第{chapter_number - 1}章已保存原文：\n{previous_source}\n\n" if previous_source else "")
            + (info.get("anchors") or "")
        )

        # 作者意见修订同样注入文风基准：否则「按意见改」会把文风一起改掉
        # （这条路径以前完全没有文风标准，只有作者的一句话意见）。
        style_baseline = ""
        try:
            from app.services.style_baseline import baseline_for_prompt

            with SessionLocal() as db2:
                story2 = db2.get(Story, ctx.deps.story_id)
                if story2 is not None:
                    style_baseline = baseline_for_prompt(db2, story2)
        except Exception as exc:
            logger.warning("文风基准获取失败（不影响修订）: %s", exc)

        explicit_target = _requested_word_target(ctx.deps.user_message)
        chapter_run.record_stage(run_id, "draft", "started", {"feedback": feedback[:200]})
        revised = await revise_with_feedback(
            cfg, old, feedback, chapter_title=title, style_baseline=style_baseline,
            continuity_context=continuity_context,
            author_request=(getattr(ctx.deps, "user_message", "") or "").strip(),
            target_words=explicit_target,
        )
        if revised == old or len(revised) < 200:
            raise UpstreamError("修订失败：生成内容无效")
        _hard_length_gate(ctx.deps, chapter_number, revised, explicit_target)
        chapter_run.record_stage(run_id, "draft", "ok", {"chars": len(revised)})

        try:
            _commit_chapter_html(
                ctx, chapter_number, _content_to_html(revised),
                expected_content_version=content_version,
                expected_previous_content_version=info.get("prev_content_version"),
            )
        except AppError as exc:
            ctx.deps.turn_retained_drafts[chapter_number] = revised
            ctx.deps.turn_draft_reasons[chapter_number] = str(exc)
            raise
        chapter_run.record_stage(run_id, "commit", "ok")
        _after_write_sync(ctx, chapter_number, kind="revise")
        # 累计漂移（B2）：修订只对上一稿比看不见「离初稿多远」。初稿 = 该章
        # 最早的历史快照（保存前自动落 chapter_revisions，天然有）。只可见不设闸
        # —— 跨版本阈值从未定标，先让它出现在工具结果里，由 agent 报告给作者。
        drift_note = ""
        cum_drift: float | None = None
        try:
            from app.services.style_baseline import paired_drift

            with SessionLocal() as db3:
                first_rev = (
                    db3.query(ChapterRevision.novel_content)
                    .join(Chapter, Chapter.id == ChapterRevision.chapter_id)
                    .filter(
                        Chapter.story_id == ctx.deps.story_id,
                        Chapter.chapter_number == chapter_number,
                    )
                    .order_by(ChapterRevision.id.asc())
                    .first()
                )
            first_text = _html_to_text(first_rev[0] or "") if first_rev and first_rev[0] else ""
            if len(first_text) >= 200:
                cum = paired_drift(first_text, revised)
                if cum is not None:
                    drift_note = f"，距初稿累计漂移 {cum:.3f}"
                    cum_drift = cum
        except Exception as exc:  # noqa: BLE001 可见性失败不阻塞修订
            logger.debug("累计漂移计算跳过: %s", exc)
        try:
            from app.services.revise_trace import append_revise_trace

            append_revise_trace(
                kind="agent", story_id=ctx.deps.story_id, chapter=chapter_number,
                feedback=feedback[:200], chars=len(revised), cum_drift=cum_drift,
            )
        except Exception:  # noqa: BLE001 账本失败不影响写作
            pass
        sync_note = ("事实同步已排入后台，尚未确认完成。" if ctx.deps.auto_sync
                     else "本轮未启用自动事实同步。")
        chapter_run.finish_run(run_id, "succeeded")
        return (f"已基于上稿修订第{chapter_number}章《{title}》（{count_content_words(_content_to_html(revised))} 字{drift_note}）。"
                + sync_note)
    except (RuntimeError, AppError) as exc:
        if run_id:
            chapter_run.finish_run(run_id, "failed", error=str(exc)[:500])
        raise
    except Exception as exc:
        if run_id:
            chapter_run.finish_run(run_id, "failed", error=str(exc)[:500])
        logger.warning("revise_chapter 失败: %s", exc)
        raise BadRequest("章节修订失败") from exc
