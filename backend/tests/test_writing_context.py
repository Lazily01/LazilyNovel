"""开写状态卡服务测试：章节元信息 / 在场角色 / 伏笔年龄（纯规则，不消耗 LLM）。"""
from __future__ import annotations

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


def test_pick_current_characters_matches_text():
    """角色名出现在本章正文 → 在场。"""
    chars = [{"name": "林晓"}, {"name": "陈默"}, {"name": "路人甲"}]
    present = pick_current_characters("<p>林晓在码头等船，陈默站在一旁。</p>", chars)
    names = [c["name"] for c in present]
    assert "林晓" in names
    assert "陈默" in names
    assert "路人甲" not in names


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
