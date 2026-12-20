"""写第 N 章正文：按作品类型选文体策略落库。"""
from __future__ import annotations

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.exceptions import AppError
from app.models.task_model import TASK_WRITE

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

    if ctx.deps.progress:
        try:
            ctx.deps.progress(f"正在组装第{chapter_number}章上下文（大纲/人物状态/未收伏笔/上一章结尾）…")
        except Exception:  # noqa: BLE001 进度推送失败不影响写作
            pass
    try:
        cfg = ctx.deps.cfg_for(TASK_WRITE)
        if cfg is None:
            raise RuntimeError("写作引擎不可用：缺少模型配置")

        info = await _load_chapter_context(ctx, chapter_number)
        story = info.get("story")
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

