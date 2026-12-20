"""LLM JSON 容错解析测试：围栏 / 杂text / 截断 / 非法转义 / 宽松语法。"""
from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import pytest

from app.utils.llm_json import LLMJSONParseError, parse_llm_json, strip_code_fence


def test_clean_json_object():
    assert parse_llm_json('{"a": 1}') == {"a": 1}


def test_clean_json_array():
    assert parse_llm_json('[{"v": "第一卷"}]', expect=list) == [{"v": "第一卷"}]


def test_code_fence_wrapped():
    raw = '```json\n{"title": "夜间循环"}\n```'
    assert parse_llm_json(raw) == {"title": "夜间循环"}


def test_prose_around_json():
    raw = '好的，以下是策划案：\n{"premise": "便利店夜班"}\n希望有帮助。'
    assert parse_llm_json(raw) == {"premise": "便利店夜班"}


def test_invalid_escape_in_value():
    """真实事故回归：模型把值内引号写成 \\" 甚至 \\\\"，标准 loads 直接失败。"""
    raw = '{"name": "老人", "contempt": \\"你只有五十五分钟。\\""}'
    assert parse_llm_json(raw)["contempt"] == '你只有五十五分钟。"'


def test_trailing_comma_and_single_quotes():
    assert parse_llm_json("{'a': 1, 'b': [1, 2],}") == {"a": 1, "b": [1, 2]}


def test_truncated_json_recovers_structure():
    data = parse_llm_json('{"items": [{"name": "x"}, {"na')
    assert data["items"][0] == {"name": "x"}


def test_type_mismatch_raises():
    with pytest.raises(LLMJSONParseError):
        parse_llm_json('{"a": 1}', expect=list)


def test_empty_raises():
    with pytest.raises(LLMJSONParseError):
        parse_llm_json("   ")


def test_garbage_raises():
    with pytest.raises(LLMJSONParseError):
        parse_llm_json("这不是 JSON，一点也不像。")


def test_strip_code_fence_variants():
    assert strip_code_fence('```\n{"a":1}\n```') == '{"a":1}'
    assert strip_code_fence('```json\n[1]\n```') == "[1]"
    assert strip_code_fence('{"a": 1}') == '{"a": 1}'
