"""手动续写：带着 canon 与本章目标字数进 prompt，而不是固定 600 token。"""
from __future__ import annotations

import pytest

from app.services import text_model
from app.services.text_model import TextModelConfig, stream_ai_assist


def _cfg() -> TextModelConfig:
    return TextModelConfig(base_url="https://example.test/v1", model="m", api_key="k")


@pytest.mark.asyncio
async def test_continue_writes_to_chapter_target_with_canon(monkeypatch):
    captured: dict = {}

    async def fake_stream(messages, cfg, **kwargs):
        captured["messages"] = messages
        captured["kwargs"] = kwargs
        yield "续写"

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    chunks = [
        chunk async for chunk in stream_ai_assist(
            "continue", "已写正文", "", _cfg(),
            canon_block="【设定硬约束】姐姐=林岚", target_words=2000,
        )
    ]

    assert chunks == ["续写"]
    assert "姐姐=林岚" in captured["kwargs"]["system_prompt"]
    assert "2000" in captured["kwargs"]["system_prompt"]
    assert "200-400 字" not in captured["kwargs"]["system_prompt"]
    assert "2000" in captured["messages"][0]["content"]
    assert "写满本章" in captured["messages"][0]["content"]
    assert captured["kwargs"]["max_tokens"] > 600
    assert captured["kwargs"]["disable_reasoning"] is True


@pytest.mark.asyncio
async def test_continue_without_target_keeps_segment_budget(monkeypatch):
    captured: dict = {}

    async def fake_stream(messages, cfg, **kwargs):
        captured["messages"] = messages
        captured["kwargs"] = kwargs
        yield "续写"

    monkeypatch.setattr(text_model, "stream_with_system", fake_stream)
    _ = [chunk async for chunk in stream_ai_assist("continue", "已写正文", "", _cfg())]

    assert "写满本章" not in captured["messages"][0]["content"]
    assert captured["kwargs"]["max_tokens"] == 600
