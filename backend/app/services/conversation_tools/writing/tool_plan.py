"""现场规划节拍卡（写正文前，结果对作者可见）。"""
from __future__ import annotations

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.models.task_model import TASK_BEATS

from ..deps import _ConvDeps
from ._beats import _get_or_generate_beats
from ._context import _load_chapter_context

logger = get_logger("services.conversation_tools.writing")

async def plan_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    guidance: str = "",
) -> str:
    """为第 N 章现场规划节拍卡（写正文前调用，结合前文与设定，结果对作者可见）。

    使用场景：写某章前先规划本章怎么走（核心事件/情绪/章末钩子），作者看到规划后
    再调 write_chapter 写正文；write_chapter 会复用本次规划结果，不会重复生成。
    chapter_number：章节号（从 1 开始）。
    guidance：作者对本章的额外要求（可选）。
    """
    from ._guard import _intent_refusal

    intent = _intent_refusal(ctx.deps, "节拍规划")
    if intent:
        return intent
    cfg = ctx.deps.cfg_for(TASK_BEATS)
    if cfg is None:
        raise RuntimeError("写作引擎不可用：缺少模型配置")
    info = await _load_chapter_context(ctx, chapter_number)
    beats = await _get_or_generate_beats(
        ctx, cfg,
        chapter_number=chapter_number,
        info=info,
        guidance=(guidance or "").strip(),
    )
    if not beats:
        return f"第{chapter_number}章《{info['title']}》节拍规划失败。"
    return f"第{chapter_number}章《{info['title']}》节拍规划：\n{beats}"

