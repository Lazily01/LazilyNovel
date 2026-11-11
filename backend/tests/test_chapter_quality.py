"""质量门禁与唯一七维盲评的测试。"""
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

from app.services.chapter_quality import build_quality_rubric, check_chapter_quality_items
from app.services.text_model import TextModelConfig

CFG = TextModelConfig(base_url="http://test.local/v1", model="test-model", api_key="test")

RUBRIC_JSON = (
    '{"scores":{"opening_hook":8,"dialogue_naturalness":7,"character_voice":7,'
    '"scene_specificity":8,"chapter_end_pull":8,"cross_chapter_consistency":7,'
    '"human_texture":6},"one_line":"节奏偏快但钩子强","weakest":"human_texture"}'
)


class TestBuildQualityRubric:
    async def test_success(self, monkeypatch):
        async def fake_complete(messages, cfg, **kwargs):
            return RUBRIC_JSON

        monkeypatch.setattr("app.services.text_model.complete_chat", fake_complete)
        r = await build_quality_rubric("第一章", "正文内容。", "主线", 2000, CFG)
        assert r is not None
        assert r["scores"]["opening_hook"] == 8
        assert r["summary"] == "节奏偏快但钩子强"
        assert r["weighted"] > 0

    async def test_bad_format_returns_none(self, monkeypatch):
        async def fake_complete(messages, cfg, **kwargs):
            return "完全不是JSON的输出"

        monkeypatch.setattr("app.services.text_model.complete_chat", fake_complete)
        r = await build_quality_rubric("第一章", "正文内容。", "主线", 2000, CFG)
        assert r is None

    async def test_empty_body_returns_none(self, monkeypatch):
        async def fake_complete(messages, cfg, **kwargs):
            raise AssertionError("不应调用 LLM")

        monkeypatch.setattr("app.services.text_model.complete_chat", fake_complete)
        r = await build_quality_rubric("第一章", "", "主线", 2000, CFG)
        assert r is None


def test_dialogue_ratio_flags_all_dialogue_chapter():
    text = "\n\n".join(["“你来了，我等了你整整一个晚上，你知不知道我有多担心你。”"] * 100)
    metrics, items = check_chapter_quality_items(text)
    assert metrics["dialogue_pct"] > 75
    assert any(item.code == "dialogue_pct" for item in items)


def test_normal_mixed_prose_is_not_flagged_for_dialogue_ratio():
    text = "雨落在铁皮棚上，声音很密。江砚把车钥匙攥在手心，钥匙齿硌着掌纹。\n\n“走吧。”他说。\n\n他推开门，冷风灌进来，灯在身后晃了一下。"
    metrics, items = check_chapter_quality_items(text)
    assert 0 < metrics["dialogue_pct"] < 75
    assert not any(item.code == "dialogue_pct" for item in items)
