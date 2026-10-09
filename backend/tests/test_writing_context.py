"""开写状态卡服务测试：章节元信息 / 在场角色 / 伏笔年龄（纯规则，不消耗 LLM）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.writing_context import (
    annotate_foreshadowing_age,
    collect_recent_chapters,
    html_to_plain,
    pick_current_characters,
    character_role_tags,
    character_profile_tags,
    chapter_setting,
)


class _FakeChapter:
    def __init__(self, number, title, content):
        self.chapter_number = number
        self.title = title
        self.novel_content = content


def test_html_to_plain_strips_tags():
    """HTML 转纯文本：剥标签保留段落换行。"""
    plain = html_to_plain("<p>第一段。</p><p>第二段。</p>")
    assert "第一段。" in plain
    assert "第二段。" in plain
    assert "<p>" not in plain


def test_collect_recent_chapters_returns_meta_only():
    """最近章节只返回元信息（标题/字数），不含规则截取的伪摘要。"""
    chapters = [_FakeChapter(i, f"第{i}章", f"<p>内容{i * 100}字。</p>") for i in range(1, 10)]
    recent = collect_recent_chapters(current_chapter_number=9, chapters=chapters)
    assert [c["chapter_number"] for c in recent] == [6, 7, 8]
    assert all(c["title"] for c in recent)
    assert "summary" not in recent[0]


def test_pick_current_characters_requires_explicit_presence():
    """Only confirmed live-scene names count; mention-only characters stay in memory."""
    chars = [{"name": "秦岚"}, {"name": "老陈"}, {"name": "哥哥"}]
    present = pick_current_characters(chars, {"秦岚", "老陈"})
    names = [c["name"] for c in present]
    assert names == ["秦岚", "老陈"]
    assert pick_current_characters(chars, None) == []


@pytest.mark.asyncio
async def test_writing_context_does_not_guess_presence_from_legacy_mentions(monkeypatch):
    from app.routers import analysis
    from app.services import memory_facts

    async def fake_world(*args, **kwargs):
        return {"characters": [{"name": "秦岚", "summary": "回忆里童年受伤", "attributes": {"current_state": ""}},
            {"name": "老陈"}, {"name": "哥哥"}], "foreshadowing": []}

    async def unknown_presence(*args, **kwargs):
        return None

    async def no_corrections(*args, **kwargs):
        return []

    monkeypatch.setattr(analysis, "_collect_writing_context", lambda *args: [])
    monkeypatch.setattr(analysis, "_load_character_tags", lambda *args: {"秦岚": "主角"})
    monkeypatch.setattr(analysis, "_load_character_profile_tags", lambda *args: {})
    monkeypatch.setattr(memory_facts, "get_story_world_state", fake_world)
    monkeypatch.setattr(memory_facts, "get_explicit_chapter_presence", unknown_presence, raising=False)
    monkeypatch.setattr(memory_facts, "get_chapter_memory_fact", unknown_presence)
    monkeypatch.setattr(memory_facts, "_load_fact_corrections", no_corrections)
    chapter = SimpleNamespace(
        id=7172, story_id=131, chapter_number=1, title="新票与旧票",
        novel_content="<p>秦岚想起哥哥的票，老陈坐在门口。</p>",
    )

    unknown = await analysis.chapter_writing_context(chapter=chapter, db=None)
    assert unknown.current_characters == []
    assert unknown.current_characters_known is False

    async def confirmed_presence(*args, **kwargs):
        return {"秦岚", "老陈"}

    monkeypatch.setattr(memory_facts, "get_explicit_chapter_presence", confirmed_presence)
    known = await analysis.chapter_writing_context(chapter=chapter, db=None)
    assert [c.name for c in known.current_characters] == ["秦岚", "老陈"]
    assert known.current_characters_known is True
    assert known.current_characters[0].role_tag == "主角"
    assert known.current_characters[0].display_summary == ""
    assert known.current_characters[1].role_tag == "角色"


def test_character_roles_use_saved_settings_and_keep_unknown_unknown():
    tags = character_role_tags(
        '{"characters":[{"name":"许宁","roleType":"main","tag":"沉稳"},'
        '{"name":"老陈","roleType":"secondary","tag":"故人"}]}',
        {"protagonist": {"name": "旧主角"}, "supporting_cast": [{"name": "副手"}]},
    )
    assert tags == {"旧主角": "主角", "副手": "配角", "许宁": "主角", "老陈": "配角"}
    assert character_profile_tags('{"characters":[{"name":"老陈","roleType":"secondary","tag":"冷漠"}]}') == {"老陈": ["冷漠"]}
    assert character_role_tags("某人被经常提起，可能是主角", {}) == {}


def test_setting_keeps_main_scene_separate_from_recollections_and_plans():
    import hashlib
    from src.models.chapter_fact import ChapterFact

    content = "<p>清晨，宁安坐在屋里。</p><p>他记得昨晚的暴雨，明天要去停车场。</p>"
    plain = html_to_plain(content)
    fact = ChapterFact(novel_id="qa", chapter_id=3,
        source_digest=hashlib.sha256(plain.encode()).hexdigest(), scene_contexts=[
            {"narrative_frame": "current", "time": "清晨", "time_evidence": "清晨，宁安坐在屋里。",
             "location": "屋里", "location_evidence": "清晨，宁安坐在屋里。"},
            {"narrative_frame": "flashback", "environment": "暴雨", "environment_evidence": "昨晚的暴雨"},
            {"narrative_frame": "planned", "time": "明天", "time_evidence": "明天要去停车场",
             "location": "停车场", "location_evidence": "明天要去停车场"},
        ])
    result = chapter_setting(content, fact)
    assert result == {"time": "清晨", "location": "屋里", "environment": "", "source": "extraction"}
    assert chapter_setting("<p>新正文</p>", fact)["source"] == "unsynced"
    assert chapter_setting(content, None)["time"] == ""


def test_all_current_characters_are_counted():
    characters = [{"name": f"人物{i}"} for i in range(12)]
    assert len(pick_current_characters(characters, {c["name"] for c in characters})) == 12


def test_visible_distant_building_does_not_replace_verified_participant_scene():
    import hashlib
    from src.models.chapter_fact import ChapterFact

    plain = "宁安在渡口等人。隔河的钟楼亮着灯。"
    fact = ChapterFact(novel_id="qa", chapter_id=3,
        source_digest=hashlib.sha256(plain.encode()).hexdigest(), characters=[{
            "name": "宁安", "location_observations": [{"location": "渡口",
                "evidence": "宁安在渡口等人。", "narrative_frame": "current"}],
        }], scene_contexts=[
            {"narrative_frame": "current", "location": "渡口", "location_evidence": "宁安在渡口等人。"},
            {"narrative_frame": "current", "location": "钟楼", "location_evidence": "隔河的钟楼亮着灯。",
                "environment": "亮着灯", "environment_evidence": "隔河的钟楼亮着灯。"},
        ])
    assert chapter_setting(plain, fact)["location"] == "渡口"


def test_participant_room_keeps_its_sourced_parent_building_scene():
    import hashlib
    from src.models.chapter_fact import ChapterFact

    plain = "宁安在值班室等人。医院已经熄灯。"
    fact = ChapterFact(novel_id="qa", chapter_id=3,
        source_digest=hashlib.sha256(plain.encode()).hexdigest(), characters=[{
            "name": "宁安", "location_observations": [{"location": "值班室",
                "evidence": "宁安在值班室等人。", "narrative_frame": "current"}],
        }], locations=[{"name": "值班室", "type": "房间", "parent": "医院"}],
        scene_contexts=[{"narrative_frame": "current", "location": "医院",
            "location_evidence": "医院已经熄灯。", "environment": "熄灯",
            "environment_evidence": "医院已经熄灯。"}])
    assert chapter_setting(plain, fact)["location"] == "医院"


def test_reported_offscreen_event_does_not_replace_current_conversation_setting():
    import hashlib
    from src.models.chapter_fact import ChapterFact
    from src.extraction.post_validate import apply_deterministic_fixes

    content = "<p>清晨，宁安在屋里接电话。</p><p>医生说父亲昨夜在城北医院醒过一次。</p>"
    plain = html_to_plain(content)
    fact = ChapterFact(novel_id="qa", chapter_id=3,
        source_digest=hashlib.sha256(plain.encode()).hexdigest(), scene_contexts=[
            {"narrative_frame": "current", "time": "清晨", "time_evidence": "清晨，宁安在屋里接电话。",
             "location": "屋里", "location_evidence": "清晨，宁安在屋里接电话。"},
            {"narrative_frame": "reported", "time": "昨夜", "time_evidence": "医生说父亲昨夜在城北医院醒过一次。",
             "location": "城北医院", "location_evidence": "医生说父亲昨夜在城北医院醒过一次。"},
        ])
    cleaned = apply_deterministic_fixes(fact, plain)
    assert cleaned.scene_contexts[1].narrative_frame == "reported"
    assert chapter_setting(content, cleaned) == {
        "time": "清晨", "location": "屋里", "environment": "", "source": "extraction",
    }


def test_annotate_foreshadowing_age():
    """待回收伏笔标注已隔章节数，按隔得久排序。"""
    items = [
        {"name": "玉佩", "attributes": {"status": "pending"}, "summary": "第40章出现玉佩"},
        {"name": "旧信", "attributes": {"status": "pending"}, "summary": "第120章出现旧信"},
        {"name": "已回收", "attributes": {"status": "paid_off"}, "summary": "第10章"},
    ]
    result = annotate_foreshadowing_age(items, current_chapter_number=150)
    assert [f["name"] for f in result] == ["玉佩", "旧信"]  # 已回收被过滤
    assert result[0]["age_chapters"] == 110  # 150-40
    assert result[1]["age_chapters"] == 30


def test_annotate_foreshadowing_age_skips_future():
    """比当前章还晚才埋的伏笔（整本已完结书导入常见）不进待回收，
    否则会算出 max(0, 负数)=0 被显示成「本章」，误导作者。"""
    items = [
        {"name": "当前章埋的", "attributes": {"status": "pending"}, "summary": "第3章埋下"},
        {"name": "结局才埋的", "attributes": {"status": "pending"}, "summary": "第29章埋下：尚未发生"},
    ]
    result = annotate_foreshadowing_age(items, current_chapter_number=3)
    assert [f["name"] for f in result] == ["当前章埋的"]
    assert result[0]["age_chapters"] == 0
