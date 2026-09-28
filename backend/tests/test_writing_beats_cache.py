from types import SimpleNamespace

import pytest

from app.services.conversation_tools.cache import _BEATS_CACHE
from app.services.conversation_tools.writing._beats import _get_or_generate_beats


def _info(**changes):
    info = {
        "title": "第四章",
        "summary": "发现时钟秘密",
        "style_note": "",
        "prev_ending": "老陈说：明天再来。",
        "genre": "悬疑",
        "audience": "",
        "anchors": "时钟永远停在三点十七分。",
    }
    return info | changes


@pytest.mark.asyncio
async def test_beats_cache_reuses_same_context_but_not_changed_facts(monkeypatch):
    calls = []

    async def fake_generate(_cfg, **kwargs):
        calls.append(kwargs)
        return f"节拍 {len(calls)}"

    monkeypatch.setattr("app.services.chapter_writer.generate_chapter_beats", fake_generate)
    ctx = SimpleNamespace(deps=SimpleNamespace(story_id=991))
    _BEATS_CACHE.clear()
    try:
        first = await _get_or_generate_beats(ctx, object(), chapter_number=4, info=_info(), guidance="")
        again = await _get_or_generate_beats(ctx, object(), chapter_number=4, info=_info(), guidance="")
        changed = await _get_or_generate_beats(
            ctx, object(), chapter_number=4,
            info=_info(anchors="时钟永远停在三点十八分。"), guidance="",
        )
        assert (first, again, changed) == ("节拍 1", "节拍 1", "节拍 2")
        assert len(calls) == 2
    finally:
        _BEATS_CACHE.clear()


@pytest.mark.asyncio
async def test_beats_cache_is_bounded(monkeypatch):
    async def fake_generate(_cfg, **_kwargs):
        return "节拍"

    monkeypatch.setattr("app.services.chapter_writer.generate_chapter_beats", fake_generate)
    ctx = SimpleNamespace(deps=SimpleNamespace(story_id=992))
    _BEATS_CACHE.clear()
    try:
        for number in range(220):
            await _get_or_generate_beats(
                ctx, object(), chapter_number=number + 1, info=_info(), guidance="",
            )
        assert len(_BEATS_CACHE) <= 200
    finally:
        _BEATS_CACHE.clear()
