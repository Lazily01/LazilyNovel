"""质量评估标尺测试：JSON/代码块/坏格式三种解析路径。"""
from __future__ import annotations

import sys
import types
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services import chapter_quality
from app.services.chapter_quality import _parse_rubric, build_quality_rubric
from app.services.text_model import TextModelConfig

CFG = TextModelConfig(base_url="http://test.local/v1", model="test-model", api_key="test")


class TestParseRubric:
    def test_plain_json(self):
        raw = '{"scores":{"pace":8,"hook":7,"dialogue":6,"tension":5,"deviation":9},"summary":"节奏偏快但钩子强","weakest":"dialogue"}'
        r = _parse_rubric(raw)
        assert r is not None
        assert r["scores"]["pace"] == 8
        assert r["scores"]["deviation"] == 9
        assert r["weakest"] == "dialogue"

    def test_codeblock_json(self):
        raw = '```json\n{"scores":{"pace":8,"hook":7,"dialogue":6,"tension":5,"deviation":9},"summary":"s","weakest":"pace"}\n```'
        r = _parse_rubric(raw)
        assert r is not None
        assert r["scores"]["pace"] == 8

    def test_bad_text_returns_none(self):
        assert _parse_rubric("这章写得不错，节奏很好。") is None

    def test_missing_dimension_returns_none(self):
        assert _parse_rubric('{"scores":{"pace":8},"summary":"s","weakest":"pace"}') is None

    def test_score_clamped(self):
        r = _parse_rubric('{"scores":{"pace":15,"hook":-2,"dialogue":6,"tension":5,"deviation":9},"summary":"s","weakest":"pace"}')
        assert r is not None
        assert r["scores"]["pace"] == 10
        assert r["scores"]["hook"] == 0


class TestBuildQualityRubric:
    async def test_success(self, monkeypatch):
        async def fake_complete(messages, cfg, **kwargs):
            return '{"scores":{"pace":8,"hook":7,"dialogue":6,"tension":5,"deviation":9},"summary":"s","weakest":"dialogue"}'

        monkeypatch.setattr(chapter_quality, "complete_chat", fake_complete)
        r = await build_quality_rubric("第一章", "正文内容。", "主线", 2000, CFG)
        assert r is not None
        assert r["scores"]["hook"] == 7

    async def test_bad_format_returns_none(self, monkeypatch):
        async def fake_complete(messages, cfg, **kwargs):
            return "完全不是JSON的输出"

        monkeypatch.setattr(chapter_quality, "complete_chat", fake_complete)
        r = await build_quality_rubric("第一章", "正文内容。", "主线", 2000, CFG)
        assert r is None

    async def test_empty_body_returns_none(self, monkeypatch):
        async def fake_complete(messages, cfg, **kwargs):
            raise AssertionError("不应调用 LLM")

        monkeypatch.setattr(chapter_quality, "complete_chat", fake_complete)
        r = await build_quality_rubric("第一章", "", "主线", 2000, CFG)
        assert r is None
