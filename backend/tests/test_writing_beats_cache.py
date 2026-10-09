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


@pytest.mark.asyncio
async def test_beats_cache_tracks_original_author_and_full_prior_source(monkeypatch):
    calls = []

    async def generate(_cfg, **kwargs):
        calls.append(kwargs)
        return f"节拍{len(calls)}"

    monkeypatch.setattr("app.services.chapter_writer.generate_chapter_beats", generate)
    ctx = SimpleNamespace(deps=SimpleNamespace(story_id=993, user_message="本章保持清晨。"))
    _BEATS_CACHE.clear()
    try:
        info = _info(prev_source_excerpt="清晨六点离家。老陈说：明天再来。")
        first = await _get_or_generate_beats(ctx, object(), chapter_number=4, info=info, guidance="")
        same = await _get_or_generate_beats(ctx, object(), chapter_number=4, info=info, guidance="")
        ctx.deps.user_message = "明确经过一天后，再写晚间。"
        changed_author = await _get_or_generate_beats(ctx, object(), chapter_number=4, info=info, guidance="")
        changed_source = await _get_or_generate_beats(ctx, object(), chapter_number=4,
            info=info | {"prev_source_excerpt": "下午六点离家。老陈说：明天再来。"}, guidance="")
        assert (first, same, changed_author, changed_source) == ("节拍1", "节拍1", "节拍2", "节拍3")
        assert calls[0]["author_request"] == "本章保持清晨。"
        assert calls[2]["prev_source_excerpt"].startswith("下午六点")
    finally:
        _BEATS_CACHE.clear()
