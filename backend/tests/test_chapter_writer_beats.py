from app.services.chapter_writer import _render_beats
import pytest


def test_render_beats_keeps_complete_fact_instead_of_cutting_mid_sentence():
    fact = "次日凌晨再进入候车厅，墙上的钟始终停在三点十七分；即使广播报时，指针也不移动。"
    beats = _render_beats({"timeline": fact, "items": [{"name": "挂钟", "state": fact}]})

    assert f"时间：{fact}" in beats
    assert f"道具·挂钟，状态：{fact}" in beats


@pytest.mark.asyncio
async def test_writer_system_word_range_matches_story_target(monkeypatch):
    from app.services import text_model
    from app.services.chapter_writer import stream_chapter_body

    prompts: list[str] = []

    async def fake_stream(*_args, system_prompt: str, **_kwargs):
        prompts.append(system_prompt)
        yield "陈凡推开丹房门。" * 30

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    await stream_chapter_body(
        object(), chapter_title="逆炼之秘", chapter_summary="丹房出事",
        target_words=1200, run_quality_gate=False,
    )
    assert "只写这一章正文（1000-1400字）" in prompts[0]
    assert "1500-3000字" not in prompts[0]
