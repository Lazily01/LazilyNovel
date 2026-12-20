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
from app.exceptions import AppError, BadRequest, Conflict, UpstreamError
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
        from app.services.chapter_writer import patch_chapter_body

        with SessionLocal() as db:
            story = db.get(Story, ctx.deps.story_id)
            story_length_type = story.length_type if story else ""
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
        from app.services.chapter_quality_controller import judge_author_edit
        from app.services.chapter_quality_pipeline import (
            evaluate_with_continuity,
            normalize_body_for_quality,
            previous_texts_from_info,
        )

        previous_texts = previous_texts_from_info(info)
        before_snapshot, _ = evaluate_with_continuity(
            old,
            contract=info.get("contract"),
            hero=info.get("protagonist_name", ""),
            previous_texts=previous_texts,
        )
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
        edit_target = explicit_target or info.get("target_words")
        chapter_run.record_stage(run_id, "draft", "started", {"feedback": feedback[:200]})
        quality_note = ""
        if story_length_type == "script":
            from app.services.script_writer import (
                load_script_outline,
                revise_episode_with_quality,
            )

            with SessionLocal() as db4:
                outline = load_script_outline(db4, ctx.deps.story_id)
            if not outline:
                raise UpstreamError("短剧大纲不存在，无法修订本集")
            revised, report, improved = await revise_episode_with_quality(
                cfg,
                outline,
                chapter_number,
                old,
                feedback,
                anchors=continuity_context,
                style_layer=info.get("style_layer", ""),
            )
            if not improved:
                raise UpstreamError("修订稿未通过剧本格式/质量复检，已保留原稿")
            gates = report.get("gates") or []
            passed = sum(1 for gate in gates if gate.get("ok"))
            quality_note = f"；剧本质量门 {passed}/{len(gates)}"
        else:
            patch = await patch_chapter_body(
                cfg,
                old,
                [feedback],
                chapter_title=title,
                style_baseline=style_baseline,
                continuity_context=continuity_context,
                author_request=(getattr(ctx.deps, "user_message", "") or "").strip(),
                    target_words=edit_target,
                style_layer=info.get("style_layer", ""),
            )
            if patch.error:
                raise UpstreamError(f"定向改稿失败：{patch.error}；已保留原稿")
            revised = patch.text
            quality_note += f"；定向补丁 {patch.operations} 段"
        if revised == old or len(revised) < 200:
            raise UpstreamError("修订失败：生成内容无效")

        with SessionLocal() as db_current:
            current = (
                db_current.query(Chapter)
                .filter(
                    Chapter.story_id == ctx.deps.story_id,
                    Chapter.chapter_number == chapter_number,
                )
                .first()
            )
            if (current.content_version if current else 0) != content_version:
                raise Conflict(
                    "这一章在改稿期间已被修改，修订稿未覆盖新稿",
                    detail={"current_version": current.content_version if current else 0},
                )

        if story_length_type != "script":
            # 与自动写作路径共用同一套确定性后处理 + 跨章评估（唯一入口）。
            normalized = normalize_body_for_quality(
                revised,
                contract=info.get("contract"),
                hero=info.get("protagonist_name", ""),
                quote_prefer_corner=info.get("quote_prefer_corner"),
                include_canon_fix=False,
                previous_texts=previous_texts,
            )
            revised = normalized.body
            _hard_length_gate(ctx.deps, chapter_number, revised, edit_target)
            candidate_snapshot = normalized.snapshot
            decision = judge_author_edit(before_snapshot, candidate_snapshot)
            if not decision.accepted:
                regressions = "、".join(decision.regressions[:5])
                raise UpstreamError(
                    "修订稿未通过质量回归"
                    + (f"（{decision.reason}：{regressions}）" if regressions else f"（{decision.reason}）")
                    + "，已保留原稿"
                )
            quality_note += (
                f"；保留原段落 {decision.preserved_ratio:.0%}"
                + (f"，文风漂移 {decision.style_drift:.3f}" if decision.style_drift is not None else "")
            )
        chapter_run.record_stage(run_id, "draft", "ok", {"chars": len(revised)})

        try:
            if story_length_type == "script":
                from app.services.script_writer import script_text_to_html

                revised_html = script_text_to_html(revised)
            else:
                revised_html = _content_to_html(revised)
            _commit_chapter_html(
                ctx, chapter_number, revised_html,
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
        from app.services import memory_facts

        sync_note = memory_facts.sync_receipt_message(
            ctx.deps.story_id, auto_sync=ctx.deps.auto_sync, panel=False,
        )
        chapter_run.finish_run(run_id, "succeeded")
        unit = "集" if story_length_type == "script" else "章"
        return (f"已基于上稿修订第{chapter_number}{unit}《{title}》（{count_content_words(_content_to_html(revised))} 字"
                f"{quality_note}{drift_note}）。"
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
