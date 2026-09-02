"""LLM 用量记录：每次主应用文本/图像调用落一条 UsageLog。

设计：
- 记录在 text_model 层自动发生（usage 数据只在响应里，调用方拿不到），
  调用方只需用 usage_scope_ctx 声明「这次调用服务于哪个章节/故事」。
- 失败静默：用量记录绝不能反过来打断写作/生成主链路。
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass

from app.core.logging import get_logger
from app.models.usage import UsageKind, UsageLog
from app.services.pricing import estimate_cost_cny_cents

logger = get_logger("services.usage_tracker")


@dataclass
class UsageScope:
    """一次 LLM 调用的归属：故事 + 章号（章号可空：无章节上下文的任务）。"""

    story_id: int | None = None
    chapter_number: int | None = None


usage_scope_ctx: contextvars.ContextVar[UsageScope | None] = contextvars.ContextVar(
    "usage_scope", default=None
)


def _resolve_chapter_id(story_id: int, chapter_number: int | None) -> int | None:
    if not story_id or chapter_number is None:
        return None
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.models.chapter import Chapter

    with SessionLocal() as db:
        return db.scalar(
            select(Chapter.id).where(
                Chapter.story_id == story_id,
                Chapter.chapter_number == chapter_number,
            )
        )


def record_usage(
    *,
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    kind: UsageKind = UsageKind.text,
) -> None:
    """落一条用量记录。失败只记日志，绝不抛给调用方。"""
    if prompt_tokens + completion_tokens <= 0:
        return
    try:
        from app.core.database import SessionLocal

        scope = usage_scope_ctx.get()
        chapter_id = (
            _resolve_chapter_id(scope.story_id, scope.chapter_number)
            if scope
            else None
        )
        with SessionLocal() as db:
            db.add(
                UsageLog(
                    user_id=1,
                    kind=kind,
                    provider=(provider or "")[:20],
                    model=(model or "")[:80],
                    tokens=prompt_tokens + completion_tokens,
                    chapter_id=chapter_id,
                    cost_estimate_cents=estimate_cost_cny_cents(
                        model or "", prompt_tokens, completion_tokens
                    ),
                    success=True,
                )
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001 用量记录失败不阻塞主链路
        logger.debug("用量记录失败: %s", exc)
