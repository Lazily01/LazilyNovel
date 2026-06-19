"""
一致性检查 service 的纯函数测试。

只测试不需要 LLM 调用的部分：
- _strip_html: HTML → 纯文本
- _parse_findings: LLM 输出 → list[dict]
- _format_world_state: state dict → prompt 文本
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

# 跟 test_split_novel.py 同样的 stub 策略
_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services.consistency_service import (  # noqa: E402
    _format_world_state,
    _parse_findings,
    _strip_html,
)


class TestStripHtml:
    def test_basic_paragraphs(self):
        assert _strip_html("<p>hello</p><p>world</p>") == "hello\nworld"

    def test_br_breaks(self):
        out = _strip_html("line 1<br/>line 2<br>line 3")
        assert out == "line 1\nline 2\nline 3"

    def test_strips_other_tags(self):
        assert _strip_html("<strong>bold</strong> and <em>italic</em>") == "bold and italic"

    def test_html_entities(self):
        assert _strip_html("<p>he said &quot;hi&quot;</p>") == 'he said "hi"'

    def test_empty(self):
        assert _strip_html("") == ""
        assert _strip_html(None) == ""  # type: ignore[arg-type]


class TestParseFindings:
    def test_valid_json_array(self):
        raw = '[{"sentence": "a", "issue": "b", "severity": "high"}]'
        out = _parse_findings(raw)
        assert out == [{"sentence": "a", "issue": "b", "severity": "high"}]

    def test_markdown_fence_stripped(self):
        raw = '```json\n[{"sentence":"x","issue":"y","severity":"low"}]\n```'
        out = _parse_findings(raw)
        assert len(out) == 1
        assert out[0]["sentence"] == "x"

    def test_unknown_severity_normalized(self):
        raw = '[{"sentence":"a","issue":"b","severity":"CRITICAL"}]'
        out = _parse_findings(raw)
        # 非 high/medium/low 都归为 medium
        assert out == [{"sentence": "a", "issue": "b", "severity": "medium"}]

    def test_missing_fields_dropped(self):
        # 没有 sentence 或没有 issue 的项被丢
        raw = '[{"sentence":"","issue":"x","severity":"high"},{"sentence":"a","severity":"high"}]'
        assert _parse_findings(raw) == []

    def test_empty_array(self):
        assert _parse_findings("[]") == []

    def test_garbage_returns_empty(self):
        assert _parse_findings("not json at all") == []
        assert _parse_findings("") == []

    def test_extracts_array_from_prose(self):
        # LLM 偶尔会在 JSON 前后添加文字，要能提取出来
        raw = '前面有点啰嗦：\n[{"sentence":"a","issue":"b","severity":"medium"}]\n好的就这样。'
        assert len(_parse_findings(raw)) == 1


class TestFormatWorldState:
    def test_empty_state(self):
        out = _format_world_state({})
        assert "暂无足够设定信息" in out

    def test_characters_section(self):
        state = {
            "characters": [
                {"name": "林浪", "attributes": {"role": "主角", "summary": "一个少年"}},
            ]
        }
        out = _format_world_state(state)
        assert "# 角色" in out
        assert "林浪" in out
        assert "主角" in out
        assert "一个少年" in out

    def test_foreshadowing_section(self):
        state = {
            "foreshadowing": [
                {"name": "黑剑", "attributes": {"status": "pending", "description": "出处不明的黑剑"}}
            ]
        }
        out = _format_world_state(state)
        assert "# 伏笔" in out
        assert "黑剑" in out
        assert "[pending]" in out

    def test_truncates_long_lists(self):
        # 30 个角色应该只取前 20
        state = {"characters": [{"name": f"角色{i}"} for i in range(30)]}
        out = _format_world_state(state)
        assert "角色19" in out
        assert "角色20" not in out
        assert "角色25" not in out
