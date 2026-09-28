"""开写状态卡服务测试：章节元信息 / 在场角色 / 伏笔年龄（纯规则，不消耗 LLM）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.writing_context import (
    annotate_foreshadowing_age,
    collect_recent_chapters,
    html_to_plain,
    pick_current_characters,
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
        return {"characters": [{"name": "秦岚"}, {"name": "老陈"}, {"name": "哥哥"}], "foreshadowing": []}

    async def unknown_presence(*args, **kwargs):
        return None

    monkeypatch.setattr(analysis, "_collect_writing_context", lambda *args: [])
    monkeypatch.setattr(memory_facts, "get_story_world_state", fake_world)
    monkeypatch.setattr(memory_facts, "get_explicit_chapter_presence", unknown_presence, raising=False)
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
