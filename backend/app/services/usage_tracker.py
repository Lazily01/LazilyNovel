"""LLM 用量记录：每次主应用文本/图像调用落一条 UsageLog。

设计：
- 记录在 text_model 层自动发生（usage 数据只在响应里，调用方拿不到），
  调用方只需用 usage_scope_ctx 声明「这次调用服务于哪个章节/故事」，用
  usage_purpose 声明「在干什么」（写/改/查/修）。
- 失败静默：用量记录绝不能反过来打断写作/生成主链路。
- 失败也记账：成功才算钱的话，「失败三次才成功」在账面上与「一次成功」无法区分，
  而作者等的正是那三次的时间。
"""
from __future__ import annotations

import contextlib
import contextvars
from dataclasses import dataclass, replace

from app.core.logging import get_logger
from app.models.usage import UsageKind, UsageLog
from shared.pricing import estimate_cost_cny_cents

logger = get_logger("services.usage_tracker")


@dataclass
class UsageScope:
    """一次 LLM 调用的归属：故事 + 章号（章号可空：无章节上下文的任务）+ 用途。"""

    story_id: int | None = None
    chapter_number: int | None = None
    purpose: str | None = None


usage_scope_ctx: contextvars.ContextVar[UsageScope | None] = contextvars.ContextVar(
    "usage_scope", default=None
)


@contextlib.contextmanager
def usage_purpose(purpose: str):
    """临时改「这次调用在干什么」，故事/章号沿用当前归属。

    写和改往往在同一个归属作用域里（同一章：先写正文，再自动修订），只有套住
    修订那一次调用，账上才分得出 draft 与 revise。
    """
    scope = usage_scope_ctx.get()
    token = usage_scope_ctx.set(
        replace(scope, purpose=purpose) if scope else UsageScope(purpose=purpose)
    )
    try:
        yield
    finally:
        usage_scope_ctx.reset(token)


def _resolve_chapter_id(story_id: int, chapter_number: int | None) -> int | None:
    if not story_id or chapter_number is None:
        return None
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from shared.models.chapter import Chapter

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
    duration_ms: int | None = None,
    success: bool = True,
    error: str | None = None,
    purpose: str | None = None,
) -> None:
    """落一条用量记录。失败只记日志，绝不抛给调用方。

    零 token 的成功调用不落库（流式取消、空响应等没有计费意义的行）；但失败一律落库
    ——上游 429、超时、空正文这些调用花了作者的时间，即使一个 token 都没吐出来。
    """
    tokens = prompt_tokens + completion_tokens
    if tokens <= 0 and success:
        return
    try:
        from app.core.database import SessionLocal

        scope = usage_scope_ctx.get()
        chapter_id = (
            _resolve_chapter_id(scope.story_id, scope.chapter_number)
            if scope
            else None
        )
        # purpose/error 落库前截断：Postgres 会为超长值报错，而这里报错等于
        # 整行丢失（被下面的 except 吞掉），宁可截断也不要丢账。
        purpose_value = purpose or (scope.purpose if scope else None)
        with SessionLocal() as db:
            # 作品可能在后台调用期间被删除；FK 不应让整条调用记录都丢掉。
            from shared.models.story import Story

            story_id = (
                scope.story_id
                if scope and scope.story_id and db.get(Story, scope.story_id)
                else None
            )
            db.add(
                UsageLog(
                    user_id=1,
                    kind=kind,
                    provider=(provider or "")[:20],
                    model=(model or "")[:80],
                    tokens=tokens,
                    chapter_id=chapter_id,
                    story_id=story_id,
                    pending_chapter_number=(
                        scope.chapter_number
                        if scope and story_id and chapter_id is None
                        else None
                    ),
                    cost_estimate_cents=estimate_cost_cny_cents(
                        model or "", prompt_tokens, completion_tokens
                    ),
                    purpose=(purpose_value[:24] if purpose_value else None),
                    duration_ms=duration_ms,
                    success=success,
                    error=(error[:255] if error else None),
                )
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001 用量记录失败不阻塞主链路
        logger.debug("用量记录失败: %s", exc)
