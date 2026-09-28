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

import asyncio
import json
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

from app.services import blueprint_service
from app.services.blueprint_service import _BLUEPRINT_PARSE_SYSTEM, blueprint_from_materials, parse_blueprint_materials
from app.services.text_model import TextModelConfig

CFG = TextModelConfig(base_url="http://test.local/v1", model="test-model", api_key="test")


class TestBlueprintFromMaterials:
    """零 LLM 确定性路径：材料里的一句话剧情直接成为 story。"""

    def test_genre_does_not_take_platform(self):
        bp = blueprint_from_materials(
            {"platform": "七猫", "genre": "模型猜的题材"}, [], [], genre="玄幻",
        )
        assert bp["spec"]["genre"] == "玄幻"

        fallback = blueprint_from_materials({"platform": "七猫"}, [], [])
        assert fallback["spec"]["genre"] == ""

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


class TestBlueprintFromPlanNames:
    """单人源：蓝图人物名单必须来自策划案圣经（人名分裂根因的结构性修复）。"""

    BIBLE = {
        "platform": "番茄",
        "core_conflict": "调解员陈默在旧城改造里替人争一口气",
        "golden_finger": "听得见当事人没说出口的那句话",
        "world_rules": ["共情只能读情绪不能读事实"],
        "protagonist": {"name": "陈默", "starting_state": "被停职的调解员"},
        "supporting_cast": [{"name": "周惠兰", "role": "旧改钉子户"}],
        "emotion_agents": [{"name": "老康", "feedback": "震惊传播"}],
        "foreshadowing_plan": [{"seed": "录音笔里的空白三秒", "setup_chapter": 1, "payoff": "真凶露馅", "payoff_chapter": 9}],
        "forbidden": ["第9章前不得揭晓录音笔来源"],
        "style_notes": "短句推进，口语化",
        "word_count": 2200,
    }
    VOLUMES = [{
        "volume": "第一卷 旧城",
        "goal": "陈默接下一桩没人敢碰的调解",
        "opponents": "开发商刘经理",
        "cost": "丢掉编制",
        "climax": "卷末调解现场翻盘",
        "chapters": [
            {"number": 1, "name": "第一章 停职", "summary": "开场冲突"},
            {"number": 2, "name": "第二章 上门", "summary": "接下委托"},
        ],
    }]

    def _bp(self) -> dict:
        return blueprint_from_materials(
            self.BIBLE, self.VOLUMES, [], length_type="long", target_words=2200,
        )

    def test_names_come_from_bible_only(self):
        """人物名单 = 主角 + 配角 + 情绪代理人，全部取自圣经原名。"""
        bp = self._bp()
        assert [c["name"] for c in bp["characters_state"]] == ["陈默", "周惠兰", "老康"]
        assert bp["characters_state"][0]["state"] == "被停职的调解员"

    def test_volume_fields_reach_blueprint(self):
        """卷目标/对手/代价/爆点进蓝图（写手每章要读「本卷目标」）。"""
        vol = self._bp()["acts"][0]["volumes"][0]
        assert vol["goal"] == "陈默接下一桩没人敢碰的调解"
        assert vol["climax"] == "卷末调解现场翻盘"
        act = self._bp()["acts"][0]
        assert act["opponents"] == "开发商刘经理"
        assert act["cost"] == "丢掉编制"
        assert act["line"].startswith("陈默接下")

    def test_forbidden_discipline_ability(self):
        """禁止提前 / 创作纪律 / 金手指一并带上，不再靠第二次 LLM 编。"""
        bp = self._bp()
        assert bp["progress"]["forbidden"] == ["第9章前不得揭晓录音笔来源"]
        assert bp["discipline"] == ["短句推进，口语化"]
        assert bp["ability_state"][0]["ability"].startswith("听得见当事人")

    def test_names_deduped_and_style_becomes_discipline(self):
        """重名只留一份；文风一句话 → 创作纪律（写手每章要读）。"""
        bible = dict(self.BIBLE)
        bible["style_notes"] = "短句推进，口语化"
        bible["emotion_agents"] = self.BIBLE["emotion_agents"] + [
            {"name": "周惠兰", "feedback": "重复出现的同一人"}
        ]
        bp = blueprint_from_materials(bible, self.VOLUMES, [], length_type="long")
        names = [c["name"] for c in bp["characters_state"]]
        assert names == ["陈默", "周惠兰", "老康"]
        assert bp["discipline"] == ["短句推进，口语化"]

    def test_detect_name_conflict_allows_shared_surname(self):
        """同姓角色可能是亲属，不能只凭姓氏要求作者改名。"""
        from app.services.story_bootstrap import detect_name_conflicts

        bp = self._bp()
        bp["characters_state"] = [
            {"name": "秦岚", "state": "寻找失踪的哥哥"},
            {"name": "秦川", "state": "秦岚的哥哥"},
        ]
        assert detect_name_conflicts(bp) == []

    def test_detect_name_conflict_warns_on_duplicate(self):
        from app.services.story_bootstrap import detect_name_conflicts

        bp = self._bp()
        bp["characters_state"] = [{"name": "林深"}, {"name": "林深"}]
        assert "重复出现" in detect_name_conflicts(bp)[0]

    def test_detect_name_conflict_clean(self):
        from app.services.story_bootstrap import detect_name_conflicts

        assert detect_name_conflicts(self._bp()) == []


class TestChapterNameGuard:
    """写后护栏：正文里有没有按规划的人名写。"""

    BP = {"characters_state": [{"name": "陈默"}, {"name": "周惠兰"}]}

    def test_hero_present_ok(self):
        body = "陈默把调解记录本合上，站起来。"
        assert blueprint_service.check_chapter_names(body, self.BP, 1) == []

    def test_hero_missing_warns(self):
        """实测症状：规划「陈默」，正文写成「林墨」。"""
        warns = blueprint_service.check_chapter_names("林墨把调解记录本合上，站起来。", self.BP, 1)
        assert len(warns) == 1
        assert "陈默" in warns[0]

    def test_alias_counts_as_hit(self):
        bp = {"characters_state": [{"name": "陈默"}], "aliases": {"陈默": ["老陈"]}}
        assert blueprint_service.check_chapter_names("老陈把记录本合上。", bp, 1) == []

    def test_no_cast_skips(self):
        assert blueprint_service.check_chapter_names("随便一段正文。", {}, 1) == []


@pytest.mark.asyncio
async def test_late_chapter_plan_completion_rejects_stale_blueprint(monkeypatch):
    """A model result based on an older blueprint must not replace an author's edit."""
    import app.models  # noqa: F401
    from app.core import database
    from app.exceptions import Conflict
    from app.services import blueprint_service_addon
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63004
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="卷章补全并发测试书"))
        db.flush()
        blueprint_service.save_story_blueprint(db, story_id, {
            "premise": "旧主线", "acts": [{
                "name": "第一卷", "range": [1, 1],
                "volumes": [{"name": "第一卷", "range": [1, 1], "chapters": []}],
            }],
        })
        db.commit()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def fake_complete(*args, **kwargs):
        entered.set()
        await release.wait()
        return json.dumps({"第一卷": {"chapters": [{
            "number": 1, "name": "迟到模型章", "summary": "旧主线的章纲",
        }]}})

    monkeypatch.setattr(blueprint_service_addon, "complete_chat", fake_complete)
    try:
        async def run_completion():
            with database.SessionLocal() as db:
                return await blueprint_service_addon.complete_missing_chapters(db, story_id, CFG)

        job = asyncio.create_task(run_completion())
        await asyncio.wait_for(entered.wait(), timeout=2)
        with database.SessionLocal() as db:
            blueprint_service.save_story_blueprint(db, story_id, {
                "premise": "作者新主线", "acts": [{
                    "name": "第一卷", "range": [1, 1],
                    "volumes": [{"name": "第一卷", "range": [1, 1], "chapters": [{
                        "number": 1, "name": "作者章", "summary": "作者手写章纲",
                    }]}],
                }],
            }, base_version=1)
            db.commit()
        release.set()
        with pytest.raises(Conflict):
            await job
        with database.SessionLocal() as db:
            current = blueprint_service.get_story_blueprint(db, story_id)
        assert current["premise"] == "作者新主线"
        assert current["acts"][0]["volumes"][0]["chapters"][0]["name"] == "作者章"
    finally:
        release.set()
        database.Base.metadata.drop_all(database.engine)


@pytest.mark.asyncio
async def test_late_chapter_plan_completion_rejects_changed_bible(monkeypatch):
    """A Bible update invalidates a generated chapter plan even without a BP version bump."""
    import app.models  # noqa: F401
    from app.core import database
    from app.exceptions import Conflict
    from app.models.analysis_result import AnalysisResult
    from app.services import blueprint_service_addon
    from shared.models.story import Story

    database.Base.metadata.create_all(database.engine)
    story_id = 63008
    with database.SessionLocal() as db:
        db.add(Story(id=story_id, user_id=1, title="圣经章纲并发测试书"))
        db.add(AnalysisResult(
            story_id=story_id, analysis_type="story_bible", summary="旧圣经",
            payload='{"core_conflict": "旧主线"}', findings_count=0,
        ))
        db.flush()
        blueprint_service.save_story_blueprint(db, story_id, {
            "premise": "", "acts": [{
                "name": "第一卷", "range": [1, 1],
                "volumes": [{"name": "第一卷", "range": [1, 1], "chapters": []}],
            }],
        })
        db.commit()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def fake_complete(*args, **kwargs):
        entered.set()
        await release.wait()
        return json.dumps({"第一卷": {"chapters": [{
            "number": 1, "name": "旧主线章", "summary": "旧故事",
        }]}})

    monkeypatch.setattr(blueprint_service_addon, "complete_chat", fake_complete)
    try:
        async def run_completion():
            with database.SessionLocal() as db:
                return await blueprint_service_addon.complete_missing_chapters(db, story_id, CFG)

        job = asyncio.create_task(run_completion())
        await asyncio.wait_for(entered.wait(), timeout=2)
        with database.SessionLocal() as db:
            db.add(AnalysisResult(
                story_id=story_id, analysis_type="story_bible", summary="新圣经",
                payload='{"core_conflict": "作者新主线"}', findings_count=0,
            ))
            db.commit()
        release.set()
        with pytest.raises(Conflict):
            await job
        with database.SessionLocal() as db:
            current = blueprint_service.get_story_blueprint(db, story_id)
        assert current["acts"][0]["volumes"][0]["chapters"] == []
    finally:
        release.set()
        database.Base.metadata.drop_all(database.engine)
