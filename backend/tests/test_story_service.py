"""
Story service 纯函数测试。

测试：
- serialize_story: ORM → dict
- load_characters: 章节 → 资产组 → 故事 三层兜底
- parse_character_profile: 字段校验
- parse_asset_group_name: 名称校验
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

_BACKEND_DIR = Path(__file__).resolve().parent.parent

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

for stub_name in ("PIL", "PIL.Image", "sentence_transformers", "graphiti_core"):
    if stub_name not in sys.modules:
        try:
            __import__(stub_name)
        except Exception:
            sys.modules[stub_name] = types.ModuleType("stub")  # type: ignore[arg-type]

from app.services.story_service import (
    load_characters,
    parse_asset_group_name,
    parse_character_profile,
)
from app.exceptions import BadRequest


class TestLoadCharacters:
    """三层兜底：章节设置 → 资产组设置 → 故事设置。"""

    def test_chapter_level_has_priority(self):
        """章节自己的角色设定优先级最高。"""
        from unittest.mock import MagicMock

        chapter = MagicMock()
        chapter.character_profiles = "章节专属角色"
        chapter.asset_group = MagicMock(character_profiles="资产组角色")
        chapter.story = MagicMock(character_profiles="故事角色")

        assert load_characters(chapter) == "章节专属角色"

    def test_falls_back_to_asset_group(self):
        """章节没有设定时，fallback 到资产组。"""
        from unittest.mock import MagicMock

        chapter = MagicMock()
        chapter.character_profiles = ""
        chapter.asset_group = MagicMock(character_profiles="资产组角色")
        chapter.story = MagicMock(character_profiles="故事角色")

        assert load_characters(chapter) == "资产组角色"

    def test_falls_back_to_story(self):
        """章节和资产组都没有时，fallback 到故事。"""
        from unittest.mock import MagicMock

        chapter = MagicMock()
        chapter.character_profiles = ""
        chapter.asset_group = MagicMock(character_profiles="")
        chapter.story = MagicMock(character_profiles="故事角色")

        assert load_characters(chapter) == "故事角色"

    def test_returns_empty_when_all_empty(self):
        """三层都没有设定时返回空字符串。"""
        from unittest.mock import MagicMock

        chapter = MagicMock()
        chapter.character_profiles = ""
        chapter.asset_group = MagicMock(character_profiles="")
        chapter.story = MagicMock(character_profiles="")

        assert load_characters(chapter) == ""

    def test_whitespace_only_treated_as_empty(self):
        """只有空白字符视为无设定。"""
        from unittest.mock import MagicMock

        chapter = MagicMock()
        chapter.character_profiles = "   "
        chapter.asset_group = MagicMock(character_profiles="资产组角色")
        chapter.story = MagicMock(character_profiles="故事角色")

        assert load_characters(chapter) == "资产组角色"


class TestParseCharacterProfile:
    def test_valid_string(self):
        assert parse_character_profile({"characters": "林浪：主角"}, max_chars=1000) == "林浪：主角"

    def test_strips_whitespace(self):
        assert parse_character_profile({"characters": "  林浪  "}, max_chars=1000) == "林浪"

    def test_rejects_non_string(self):
        with pytest.raises(BadRequest, match="must be a string"):
            parse_character_profile({"characters": 123}, max_chars=1000)

    def test_rejects_too_long(self):
        with pytest.raises(BadRequest, match="过长"):
            parse_character_profile({"characters": "x" * 101}, max_chars=100)

    def test_default_empty(self):
        assert parse_character_profile({}, max_chars=1000) == ""


class TestParseAssetGroupName:
    def test_valid_name(self):
        assert parse_asset_group_name({"name": "主角组"}) == "主角组"

    def test_uses_fallback(self):
        assert parse_asset_group_name({}) == "设定组"

    def test_strips_and_truncates(self):
        long_name = "x" * 200
        result = parse_asset_group_name({"name": long_name})
        assert len(result) == 120

    def test_rejects_non_string(self):
        with pytest.raises(BadRequest, match="must be a string"):
            parse_asset_group_name({"name": 123})