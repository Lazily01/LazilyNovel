"""蓝图服务「材料优先」测试。

核心命题：作者创作材料里已给出的章级故事（卷章大纲每章一句话剧情）
应优先成为 chapter.story；材料缺失的章 story 保持空，交给 LLM backfill
（backfill 本就只补缺 story 的章，天然兼容）。

覆盖三条路径（选择可测的最小单元）：
- blueprint_from_materials：零 LLM 确定性路径（导入书/建书骨架），story=材料 summary
- _BLUEPRINT_PARSE_SYSTEM：LLM 解析路径的 prompt 契约（要求写 story）
- parse_blueprint_materials：mock LLM 输出，验证归一化不丢 story 字段
"""
from __future__ import annotations

import json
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

from app.services import blueprint_service
from app.services.blueprint_service import _BLUEPRINT_PARSE_SYSTEM, blueprint_from_materials, parse_blueprint_materials
from app.services.text_model import TextModelConfig

CFG = TextModelConfig(base_url="http://test.local/v1", model="test-model", api_key="test")


class TestBlueprintFromMaterials:
    """零 LLM 确定性路径：材料里的一句话剧情直接成为 story。"""

    def test_story_taken_from_material_summary(self):
        """卷章大纲每章带一句话剧情 → acts[].volumes[].chapters[].story 等于它。"""
        bp = blueprint_from_materials(
            None,
            [{
                "volume": "第一卷",
                "climax": "卷末大爆发",
                "chapters": [
                    {"number": 1, "name": "第一章", "summary": "主角搬家遇到神秘邻居"},
                    {"number": 2, "name": "第二章", "summary": "邻居深夜敲门求助"},
                ],
            }],
            [1, 2],
            length_type="long",
        )
        chapters = bp["acts"][0]["volumes"][0]["chapters"]
        assert [c["story"] for c in chapters] == ["主角搬家遇到神秘邻居", "邻居深夜敲门求助"]

    def test_story_empty_when_material_missing(self):
        """材料没给该章剧情 → story 空字符串，留待 LLM backfill 补齐。"""
        bp = blueprint_from_materials(
            None,
            [{
                "volume": "第一卷",
                "chapters": [
                    {"number": 1, "name": "第一章", "summary": ""},
                ],
            }],
            [1],
            length_type="long",
        )
        assert bp["acts"][0]["volumes"][0]["chapters"][0]["story"] == ""


class TestParsePromptContract:
    """LLM 解析路径的 prompt 契约：必须要求材料 story 优先。"""

    def test_prompt_has_story_field_description(self):
        """JSON 结构说明里 story 字段要指明「优先用材料一句话剧情扩写」。"""
        assert "优先用材料里该章的一句话剧情扩写；材料没有就空字符串" in _BLUEPRINT_PARSE_SYSTEM

    def test_prompt_rule_forces_material_story(self):
        """规则中必须要求卷章大纲的一句话剧情写进 story。"""
        assert "卷章大纲里如果每章带一句话剧情/梗概，必须写进对应 chapter 的 story" in _BLUEPRINT_PARSE_SYSTEM


class TestParseBlueprintMaterialsKeepsStory:
    """LLM 解析输出归一化：chapters 的 story 字段不被丢弃。"""

    async def test_story_survives_normalization(self, monkeypatch):
        """mock LLM：返回带 story 的蓝图 JSON（有材料的章有值、没有的为空），
        归一化后 story 原样保留（_merge_blueprint 对 acts 整体替换，不做字段白名单）。"""
        raw = json.dumps({
            "version": 1,
            "length_type": "long",
            "spec": {"genre": "都市", "total_chapters": 2, "target_words": 3000,
                     "pov": "第三人称", "core_experience": ""},
            "premise": "小人物的逆袭",
            "mysteries": [],
            "rules": [],
            "acts": [{
                "name": "第一卷",
                "range": [1, 2],
                "theme": "",
                "opponents": "",
                "cost": "",
                "climax": "",
                "chapters": [
                    {"number": 1, "name": "第一章", "summary": "主角被裁员",
                     "story": "主角被裁员后决心创业，从低谷走向决意，结尾埋下转折。"},
                    {"number": 2, "name": "第二章", "summary": "面试新公司", "story": ""},
                ],
            }],
            "beats": [],
            "foreshadowing": [],
            "characters_state": [],
            "aliases": {},
            "ability_state": [],
            "progress": {},
            "discipline": [],
        }, ensure_ascii=False)

        async def fake_complete(messages, cfg, **kwargs):
            return raw

        monkeypatch.setattr(blueprint_service._materials, "complete_chat", fake_complete)
        bp = await parse_blueprint_materials({"第一卷50章大纲": "第1章 主角被裁员；第2章 面试新公司"}, CFG)

        # 契约形态：long 归一化后长篇章级大纲只在 acts[].volumes[].chapters（acts[].chapters 已迁移）
        chapters = bp["acts"][0]["volumes"][0]["chapters"]
        assert chapters[0]["story"] == "主角被裁员后决心创业，从低谷走向决意，结尾埋下转折。"
        assert chapters[1]["story"] == ""


class TestChapterStoryAdherence:
    """写后自检：对照「本章要讲的故事」零 LLM，跑偏则警告。"""

    def _bp_with_story(self, story: str, length_type: str = "long") -> dict:
        chapter = {"number": 3, "name": "测试章", "summary": "铺垫", "story": story}
        if length_type == "long":
            act = {"name": "第一卷", "range": [1, 25], "volumes": [{"name": "第一卷", "range": [1, 25], "chapters": [chapter]}]}
        else:
            act = {"name": "短篇", "range": [1, 25], "chapters": [chapter]}
        return {"length_type": length_type, "acts": [act]}

    def test_story_hit_no_warning(self):
        bp = self._bp_with_story("林晚在电台接到第十通来电，声音与自己一模一样")
        assert blueprint_service.check_chapter_story_adherence("深夜，林晚走进电台，接到了第十通来电，那声音与自己一模一样。", bp, 3) == []

    def test_story_miss_warns(self):
        bp = self._bp_with_story("林晚在电台接到第十通来电，声音与自己一模一样")
        warns = blueprint_service.check_chapter_story_adherence("早上，林晚在菜市场买菜，遇到老同学聊起房价。", bp, 3)
        assert len(warns) == 1
        assert "未见体现" in warns[0]

    def test_no_story_skipped(self):
        bp = self._bp_with_story("")
        assert blueprint_service.check_chapter_story_adherence("完全无关的正文内容。", bp, 3) == []

    def test_short_form_works(self):
        bp = self._bp_with_story("林晚找到旧电台，确认来电来自十年前", length_type="short")
        warns = blueprint_service.check_chapter_story_adherence("林晚来到废弃的旧电台，确认那通来电来自十年前。", bp, 3)
        assert warns == []
