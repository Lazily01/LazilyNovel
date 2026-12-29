"""写第 N 章正文：按作品类型选文体策略落库。"""
from __future__ import annotations

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.exceptions import AppError
from app.models.task_model import TASK_BEATS, TASK_CHECK, TASK_REVISE, TASK_WRITE
from app.services import scene_draft

from ..deps import _ConvDeps
from ._context import _load_chapter_context
from .modes import _mode_for

logger = get_logger("services.conversation_tools.writing")

async def write_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    guidance: str = "",
) -> str:
    """用专业写作引擎撰写第 N 章正文并写入该章（填充已有章节，质量最佳）。

    按作品类型自动选文体：短剧作品（length_type=script）写节拍流剧本题
    并过剧本质量门；长篇/短篇小说写小说体（节拍卡两段式 + 小说质量门）。
    使用场景：作者要求写/填充某一章正文时（新书自动生成、按大纲写第N章、
    整体重写某一章）。chapter_number：目标章节号（从 1 开始）。
    guidance：作者对本章的额外要求（可选，如"多写打斗场面""用男主视角"）。
    """
    from ._guard import _same_chapter_write_refusal

    refusal = _same_chapter_write_refusal(ctx.deps, chapter_number)
    if refusal:
        return refusal
    # 用量归属（2026-09-22）：本章的所有 LLM 调用（节拍/正文/修订/一致性检查）
    # 都记到这一章头上。此前只有向导路径声明作用域 → 89/95 章没有成本归属，
    # 「这章花了多少钱」根本查不到。
    try:
        from app.services.usage_tracker import UsageScope, usage_scope_ctx

        usage_scope_ctx.set(
            UsageScope(
                story_id=ctx.deps.story_id,
                chapter_number=chapter_number,
                purpose="draft",
            )
        )
    except Exception:  # noqa: BLE001 归属失败不影响写作
        pass

    try:
        cfg = ctx.deps.cfg_for(TASK_WRITE)
        if cfg is None:
            raise RuntimeError("写作引擎不可用：缺少模型配置")

        info = await _load_chapter_context(ctx, chapter_number)
        story = info.get("story")
        is_script = story is not None and getattr(story, "length_type", None) == "script"
        if not is_script and ctx.deps.progress:
            try:
                ctx.deps.progress(f"正在组装第{chapter_number}章上下文（大纲/人物状态/未收伏笔/上一章结尾）…")
            except Exception:  # noqa: BLE001 进度推送失败不影响写作
                pass
        if not is_script and scene_draft.engine_name() in ("v2", "scene"):
            return await _write_prose_v2(
                ctx, cfg, chapter_number, info, (guidance or "").strip(),
            )
        mode = _mode_for(story)
        return await mode.write(
            ctx, cfg, chapter_number, info, info["title"], (guidance or "").strip(),
        )
    except BaseException as exc:
        # 写失败且**确实没落库** → 放回「本章本轮已写过」的占位，让模型能在本轮重试。
        # 落了库再报错（收尾环节出问题）则保留占位，避免同章一轮写两遍。
        from ._guard import _chapter_has_text, _release_chapter_slot

        run_id = ctx.deps.chapter_run_id
        if run_id:
            from app.services import chapter_run

            # 只收尾属于本次目标章节的 run：_draft 之前失败时，deps 上可能还残留上一章 id
            stored = chapter_run.get_run(run_id)
            if stored is not None and stored.get("chapter_number") == chapter_number:
                chapter_run.finish_run(run_id, "failed", error=str(exc)[:500])
            ctx.deps.chapter_run_id = None
        if not _chapter_has_text(ctx.deps.story_id, chapter_number):
            _release_chapter_slot(ctx.deps, chapter_number)
        if not isinstance(exc, Exception):
            # CancelledError / KeyboardInterrupt 等必须原样传播，不能被包成普通失败
            raise
        if isinstance(exc, (RuntimeError, AppError)):
            raise
        logger.warning("write_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


async def _write_prose_v2(
    ctx: RunContext[_ConvDeps],
    cfg,
    chapter_number: int,
    info: dict,
    guidance: str,
) -> str:
    """可选整章流程共用版本校验、落盘与图谱联动。"""
    from shared.text_stats import count_content_words

    from app.core.database import SessionLocal
    from app.services import chapter_run, memory_facts
    from app.services.chapter_v2_pipeline import (
        auto_review_and_repair_v2,
        auto_trim_excess_similes,
        clean_v2_draft_output,
        hygiene_warnings_for_v2,
        load_v2_chapter_context_async,
        stream_chapter_single_pass,
    )
    from app.services.chapter_v2_state import (
        compute_prose_sha256,
        get_short_outline_state,
        save_evidence_review_state,
    )

    from ..textutils import _content_to_html
    from ._commit import _after_write_sync, _commit_chapter_html

    _run = chapter_run.start_run(
        ctx.deps.story_id, chapter_number, intent="write",
        canon_version=info.get("canon_version"),
    )
    ctx.deps.chapter_run_id = _run["run_id"]
    chapter_run.record_stage(_run["run_id"], "run", "started")

    with SessionLocal() as db:
        v2_ctx = await load_v2_chapter_context_async(db, ctx.deps.story_id, chapter_number)
        saved_outline = get_short_outline_state(db, ctx.deps.story_id, chapter_number)

    if ctx.deps.progress:
        try:
            ctx.deps.progress(f"正在起草第{chapter_number}章正文…")
        except Exception:  # noqa: BLE001
            pass

    short_outline = saved_outline.get("items") or []
    merged_guidance = guidance or str(saved_outline.get("guidance") or "").strip()
    target_w = int(info.get("target_words") or v2_ctx["target_words"] or 2000)
    fast_auto = bool(getattr(ctx.deps, "fast_auto_write", False))
    chunks: list[str] = []
    if fast_auto:
        # 后台自动建书写章路径关思考直出，跳过额外 planner 调用（开 low 思考先闷头想 1–2 分钟才出字）
        async for delta in stream_chapter_single_pass(
            v2_ctx, cfg, short_outline=short_outline, guidance=merged_guidance,
            target_words=target_w, disable_reasoning=True, planner=None, reasoning_effort="off",
        ):
            chunks.append(delta)
    else:
        async for delta in stream_chapter_single_pass(
            v2_ctx, cfg, short_outline=short_outline, guidance=merged_guidance,
            target_words=info.get("target_words") or v2_ctx["target_words"],
            planner=ctx.deps.cfg_for(TASK_BEATS) if scene_draft.enabled(v2_ctx) else None,
            reasoning_effort=getattr(cfg, "reasoning_effort", None),
        ):
            chunks.append(delta)

    body = clean_v2_draft_output("".join(chunks))
    # 字数兜底（仅后台 fast_auto 路径）：先扩写补篇幅，再统一做比喻轻修，避免扩写引入堆砌比喻和砖头段
    if fast_auto and count_content_words(body) < int(target_w * 0.85):
        if ctx.deps.progress:
            try:
                ctx.deps.progress(f"正在把第{chapter_number}章篇幅补足到目标字数…")
            except Exception:
                pass
        from app.services.text_model import stream_with_system as _sws
        style_hint = str(v2_ctx.get("style_note") or "").strip()[:240]
        style_line = f"文风要求：{style_hint}\n" if style_hint else ""
        expand_prompt = (
            f"把下面这章小说扩写到约 {target_w} 字（净字数不少于 {int(target_w * 0.92)} 字）。\n"
            f"{style_line}"
            "要求：保留全部已有情节、人物名、对话核心和章末落点；只在具体动作、面对面对话和对手戏细节处加厚；"
            "禁用装饰性比喻（少用“像/仿佛/如同/……般”）和“指节泛白”等套话；"
            "保持短段节奏（单段不超过 120 字，避免写成长砖头段）；"
            "严禁另起支线、严禁提前写后续章节情节，直接输出扩写后的完整章节正文，不要任何说明或标题。\n\n" + body
        )
        exp_parts: list[str] = []
        async for delta in _sws(
            messages=[{"role": "user", "content": expand_prompt}],
            cfg=cfg, system_prompt="你是小说扩写助手，只输出扩写后的正文。",
            timeout=180, first_token_timeout=45, max_tokens=12000, disable_reasoning=True,
        ):
            exp_parts.append(delta)
        cand = clean_v2_draft_output("".join(exp_parts))
        if count_content_words(cand) >= count_content_words(body):
            body = cand
    body, trimmed_similes = await auto_trim_excess_similes(v2_ctx, body, cfg)
    if len(body) < 200:
        raise RuntimeError("章节写作失败：生成内容过短")

    # 写后单轮「举证审稿 → 局部自动修稿」（drift-safe，默认开启，可通过 LAZILY_AUTO_REVIEW_REPAIR=0 关闭）
    review_cfg = ctx.deps.cfg_for(TASK_CHECK) or cfg
    revise_cfg = ctx.deps.cfg_for(TASK_REVISE) or cfg
    if ctx.deps.progress:
        try:
            ctx.deps.progress(f"正在复核第{chapter_number}章一致性并按需轻修…")
        except Exception:  # noqa: BLE001
            pass
    body, review_result, auto_repaired = await auto_review_and_repair_v2(
        v2_ctx,
        body,
        review_cfg=review_cfg,
        revise_cfg=revise_cfg,
    )

    title = info["title"] or v2_ctx["title"]
    chapter_html = _content_to_html(body)
    try:
        _commit_chapter_html(
            ctx,
            chapter_number,
            chapter_html,
            expected_content_version=info["content_version"],
            unit="章",
            title=title,
            expected_previous_content_version=info.get("prev_content_version"),
        )
    except AppError as exc:
        ctx.deps.turn_retained_drafts[chapter_number] = body
        ctx.deps.turn_draft_reasons[chapter_number] = str(exc)
        raise

    _after_write_sync(ctx, chapter_number, kind="chapter")
    if ctx.deps.chapter_run_id:
        chapter_run.finish_run(ctx.deps.chapter_run_id, "succeeded")
        ctx.deps.chapter_run_id = None
    hygiene = hygiene_warnings_for_v2(
        body,
        target_words=info.get("target_words") or v2_ctx["target_words"],
        canon_names=v2_ctx["canon_names"],
        preserves_figurative=bool(v2_ctx.get("preserves_figurative")),
        avoid_terms=v2_ctx.get("avoid_terms"),
    )
    bp_warns: list[dict] = []
    try:
        from app.services.blueprint_state_guard import check_story_upcoming_blueprints

        with SessionLocal() as db:
            bp_warns = check_story_upcoming_blueprints(db, ctx.deps.story_id, chapter_number, chapter_html)
    except Exception:  # noqa: BLE001
        pass
    if review_result is not None:
        try:
            prose_sha = compute_prose_sha256(body)
            with SessionLocal() as db:
                save_evidence_review_state(
                    db, ctx.deps.story_id, chapter_number, review_result, prose_sha256=prose_sha,
                )
        except Exception:  # noqa: BLE001
            pass
    notes: list[str] = []
    if trimmed_similes > 0:
        notes.append(f"已轻修 {trimmed_similes} 处多余比喻")
    if auto_repaired > 0:
        notes.append(f"已自动修复 {auto_repaired} 处硬伤")
    if hygiene:
        notes.append(f"后台提醒 {len(hygiene)} 条")
    if bp_warns:
        notes.append(f"后续章卡冲突提醒 {len(bp_warns)} 条")
    hyg_note = f"；{'，'.join(notes)}" if notes else ""
    sync_msg = memory_facts.sync_receipt_message(
        ctx.deps.story_id, auto_sync=ctx.deps.auto_sync, panel=True,
    )
    return (
        f"已写完第{chapter_number}章《{title}》（{count_content_words(chapter_html)} 字{hyg_note}）。{sync_msg}"
        "\n\n[内部回执指令] 这是落库回执，不含最终正文；不要根据章纲推测已写情节、时间线或道具去向。"
    )

