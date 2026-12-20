"""节拍卡获取：plan_chapter 规划过的复用缓存，否则现场生成。"""
from __future__ import annotations

import time as _time

from pydantic_ai import RunContext

from app.core.logging import get_logger

from ..cache import _BEATS_CACHE, _BEATS_TTL, _CACHE_MAX_ENTRIES
from ..deps import _ConvDeps

logger = get_logger("services.conversation_tools.writing")

async def _get_or_generate_beats(
    ctx: RunContext[_ConvDeps],
    cfg,
    *,
    chapter_number: int,
    info: dict,
    guidance: str,
) -> str:
    """取节拍卡：plan_chapter 已规划过的直接复用缓存，否则现场生成。"""
    from app.services.chapter_writer import generate_chapter_beats

    prompt_fields = ("title", "summary", "style_note", "prev_ending", "genre", "audience", "anchors")
    target_words = info.get("target_words")
    author_request = (getattr(ctx.deps, "user_message", "") or "").strip()
    previous_source = info.get("prev_source_excerpt") or ""
    key = (
        ctx.deps.story_id,
        chapter_number,
        (guidance or "").strip(),
        tuple(info[field] for field in prompt_fields),
        author_request,
        previous_source,
        target_words,
        info.get("style_layer") or info.get("style_profile") or info.get("style_note") or "",
    )
    item = _BEATS_CACHE.get(key)
    if item and _time.monotonic() - item[0] < _BEATS_TTL:
        return item[1]
    try:
        beats = await generate_chapter_beats(
            cfg,
            chapter_title=info["title"],
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            prev_ending=info["prev_ending"],
            prev_source_excerpt=previous_source,
            author_request=author_request,
            guidance=guidance,
            genre=info["genre"],
            audience=info["audience"],
            anchors=info["anchors"],
            target_words=target_words,
            style_requirements=info.get("style_layer") or info.get("style_profile") or info.get("style_note") or "",
        )
    except Exception as exc:
        logger.warning("节拍卡生成失败，降级直写: %s", exc)
        return ""
    if beats:
        _BEATS_CACHE[key] = (_time.monotonic(), beats)
        if len(_BEATS_CACHE) > _CACHE_MAX_ENTRIES:
            oldest = min(_BEATS_CACHE, key=lambda cached: _BEATS_CACHE[cached][0])
            _BEATS_CACHE.pop(oldest, None)
    return beats
