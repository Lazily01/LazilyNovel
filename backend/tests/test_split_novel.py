"""
拆书核心算法测试 —— 验证 normalize_novel_text。

G1 重构后这些函数已经从 routers/stories.py 移到 app/services/novel_split_service.py。
现在测试直接 import service 模块，无需绕过 routers package。
"""
from __future__ import annotations

import pytest

from app.services.novel_split_service import (
    _cn_to_int,
    _is_chapter_title,
    _parse_chapter_number,
    dedupe_repeated_paragraphs,
    extract_chapters_and_meta,
    normalize_novel_text,
    split_novel_chapters,
    text_to_html,
)


class TestNormalizeNovelText:
    def test_consecutive_lines_merged_into_paragraph(self):
        """格式 A：一行一句 → 连续非空行合并为段落。"""
        text = "一行一句\n继续这一段\n还在这一段\n\n下一段开始\n"
        out = normalize_novel_text(text)
        # 至少应该有"上下两段"的明确分隔
        assert "下一段开始" in out
        # 同一段内不应保留每行的换行符
        assert "一行一句\n继续这一段" not in out

    def test_multiple_blank_lines_collapsed(self):
        text = "段一\n\n\n\n段二\n"
        out = normalize_novel_text(text)
        # 不应连续出现 3 个以上的换行
        assert "\n\n\n\n" not in out

    def test_strips_inline_whitespace(self):
        """每行首尾多余空白应被去掉。"""
        text = "   hello   \n   world   \n"
        out = normalize_novel_text(text)
        # hello 和 world 因为是连续行被合并；不应残留行首/行尾空白
        assert "  hello" not in out
        assert "world  " not in out

    def test_does_not_lose_content(self):
        """所有非空行的关键词都应在输出里出现。"""
        keywords = ["开篇引子", "第一章", "他说", "她答", "终章"]
        text = "\n\n".join(keywords)
        out = normalize_novel_text(text)
        for kw in keywords:
            assert kw in out, f"keyword {kw!r} lost during normalization"

    def test_empty_input_returns_empty(self):
        assert normalize_novel_text("") == ""

    def test_only_blank_lines_returns_empty(self):
        out = normalize_novel_text("\n\n\n\n")
        assert out.strip() == ""


class TestDedupeRepeatedParagraphs:
    def test_removes_adjacent_duplicate_paragraphs(self):
        text = "第一段。\n\n第一段。\n\n第二段。\n\n第二段。"
        assert dedupe_repeated_paragraphs(text) == "第一段。\n\n第二段。"

    def test_keeps_non_adjacent_repetition(self):
        text = "第一段。\n\n第二段。\n\n第一段。"
        assert dedupe_repeated_paragraphs(text) == text

    def test_removes_repeated_contiguous_block(self):
        text = "甲段。\n\n乙段。\n\n甲段。\n\n乙段。"
        assert dedupe_repeated_paragraphs(text) == "甲段。\n\n乙段。"


class TestChineseNumberParsing:
    def test_simple_digits(self):
        assert _cn_to_int("3") == 3
        assert _cn_to_int("1402") == 1402

    def test_chinese_numbers(self):
        assert _cn_to_int("一") == 1
        assert _cn_to_int("十") == 10
        assert _cn_to_int("二十") == 20
        assert _cn_to_int("一百") == 100
        assert _cn_to_int("一百零三") == 103
        assert _cn_to_int("一千四百零二") == 1402

    def test_invalid_returns_none(self):
        assert _cn_to_int("") is None
        assert _cn_to_int("abc") is None


class TestParseChapterNumber:
    def test_arabic_numerals(self):
        assert _parse_chapter_number("第3章 测试") == 3
        assert _parse_chapter_number("第1402章 殷延鹏") == 1402

    def test_chinese_numerals(self):
        assert _parse_chapter_number("第一章 都是盒饭") == 1

    def test_spaces_between_chapter_parts(self):
        assert _parse_chapter_number("第 1 章 测试") == 1
        assert _parse_chapter_number("第　十二　回 测试") == 12

    def test_special_titles_zero(self):
        for t in ("序章", "楔子", "引子", "前言"):
            assert _parse_chapter_number(t) == 0, f"{t!r} should be 0"

    def test_english(self):
        assert _parse_chapter_number("Chapter 7") == 7
        assert _parse_chapter_number("CHAPTER 42") == 42

    def test_garbage_returns_none(self):
        assert _parse_chapter_number("这不是章节标题") is None


class TestIsChapterTitle:
    def test_too_short_rejected(self):
        assert not _is_chapter_title("啊")

    def test_special_short_titles_pass(self):
        for t in ("序章", "楔子", "引子"):
            assert _is_chapter_title(t)

    def test_section_marker_rejected(self):
        assert not _is_chapter_title("【第一卷】")

    def test_dialog_start_rejected(self):
        # 以引号开头的不作为章节
        assert not _is_chapter_title('"你说什么？"')

    def test_normal_title_pass(self):
        assert _is_chapter_title("第一章 开端")


class TestSplitNovelChapters:
    @pytest.mark.parametrize("headings", [
        ["第1章", "第2章", "第3章"],
        ["第一章", "第二章", "第三章"],
        ["第1回", "第2回", "第3回"],
        ["第1集", "第2集", "第3集"],
        ["第 1 章", "第　2　章", "第 3 章"],
        ["第1章 1", "第2章 2", "第3章 3"],
        ["第一章开篇", "第二章转折", "第三章结尾"],
        ["Chapter 1", "Chapter 2", "Chapter 3"],
    ])
    def test_explicit_markers_preserve_three_chapters_and_all_body_text(self, headings):
        bodies = ["甲章正文。" * 1700 + "甲章尾句。", "乙章正文。", "丙章正文及最后一句。"]
        text = "\n\n".join(f"{heading}\n{body}" for heading, body in zip(headings, bodies))

        chapters, _ = split_novel_chapters(text)

        assert [chapter["title"] for chapter in chapters] == headings
        assert [chapter["content"] for chapter in chapters] == [normalize_novel_text(body) for body in bodies]

    @pytest.mark.parametrize("heading", ["第1章", "第一章 开篇", "Chapter 1", "Chapter 1 Opening", "序章", "楔子"])
    def test_one_explicit_opening_chapter_does_not_become_arbitrary_chunks(self, heading):
        body = "完整正文。" * 1700 + "最后一句必须保留。"
        chapters, _ = split_novel_chapters(f"{heading}\n{body}")
        assert chapters == [{"title": heading, "content": normalize_novel_text(body)}]

    @pytest.mark.parametrize("heading", ["第1章", "序章", "尾声", "后记", "Chapter 1"])
    def test_only_explicit_marker_has_no_body_chapter(self, heading):
        assert split_novel_chapters(heading)[0] == []

    def test_one_ambiguous_internal_heading_keeps_original_text(self):
        text = "这段正文不能消失。\nChapter 1 is mentioned in the note\n后续正文也不能消失。"
        chapters, _ = split_novel_chapters(text)
        assert "".join(chapters[0]["content"].split()) == "".join(text.split())

    @pytest.mark.parametrize("preamble", [
        "他把《夜航记》放下，作者的字迹他很熟。",
        "作者坐在窗边，本书的最后一页还没有写完。",
    ])
    def test_narrative_preamble_is_not_discarded_as_book_metadata(self, preamble):
        text = f"{preamble}\n第1章 开始\n正文甲。\n第2章 后来\n正文乙。"
        chapters, _ = split_novel_chapters(text)
        assert [chapter["title"] for chapter in chapters] == ["序章", "第1章 开始", "第2章 后来"]
        assert chapters[0]["content"] == preamble

    @pytest.mark.parametrize("metadata", [
        "《夜航记》（校对版全本）\n作者：测试作者",
        "作者：测试作者\n内容简介：城里的故事。",
        "书名：夜航记\n作者：测试作者",
    ])
    def test_explicit_metadata_prefix_still_does_not_create_a_fake_preface(self, metadata):
        chapters, _ = split_novel_chapters(f"{metadata}\n第1章 开始\n正文甲。\n第2章 后来\n正文乙。")
        assert len(chapters) == 2

    def test_sentence_about_a_chapter_is_kept_as_body(self):
        sentence = "第三章之后，他来到新房子。"
        text = f"第1章 开始\n正文前句。\n{sentence}\n正文后句。\n第2章 下一天\n后文。"
        chapters, _ = split_novel_chapters(text)
        assert len(chapters) == 2
        assert sentence in chapters[0]["content"]

    def test_unspaced_question_heading_and_punctuated_spaced_heading_still_split(self):
        chapters, _ = split_novel_chapters("第一章谁来了？\n正文甲。\n第二章 你好，世界。\n正文乙。")
        assert [chapter["title"] for chapter in chapters] == ["第一章谁来了？", "第二章 你好，世界。"]

    def test_single_opening_marker_after_blank_lines_still_uses_its_body(self):
        chapters, _ = split_novel_chapters("\n\n第1章\n正文。")
        assert chapters == [{"title": "第1章", "content": "正文。"}]

    def test_basic_two_chapters(self):
        text = "第一章 开端\n\n这是第一章正文。\n\n第二章 发展\n\n这是第二章正文。\n"
        chapters, meta = split_novel_chapters(text)
        assert len(chapters) == 2
        assert chapters[0]["title"] == "第一章 开端"
        assert chapters[1]["title"] == "第二章 发展"

    def test_chapter_titles_with_spaces_are_split(self):
        text = "第 1 章 开始\n\n这是第一章的正文。\n\n第　2　章 继续\n\n这是第二章的正文。\n"
        chapters, _ = split_novel_chapters(text)
        assert [chapter["title"] for chapter in chapters] == ["第 1 章 开始", "第　2　章 继续"]

    def test_extracts_metadata(self):
        text = "《我的小说》\n作者：lazily\n内容简介：测试用书。\n\n第一章 开始\n\n正文一。\n\n第二章 继续\n\n正文二。\n"
        chapters, meta = split_novel_chapters(text)
        assert meta.get("title") == "我的小说"
        assert meta.get("author") == "lazily"
        assert "测试用书" in (meta.get("description") or "")
        # 元信息段被丢弃，只剩两章
        assert len(chapters) == 2

    def test_no_chapters_falls_back_to_chunks(self):
        # 无章节标识 → 按 8000 字切段，每段 title="第N段"
        text = "完全没有章节边界的一段长文本。" * 100
        chapters, _ = split_novel_chapters(text)
        assert len(chapters) >= 1
        assert chapters[0]["title"].startswith("第") and chapters[0]["title"].endswith("段")


class TestTextToHtml:
    def test_paragraphs_wrapped(self):
        html = text_to_html("第一段\n\n第二段")
        assert html == "<p>第一段</p><p>第二段</p>"

    def test_html_escaping(self):
        html = text_to_html("<script>alert(1)</script>")
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_empty_input(self):
        assert text_to_html("") == "<p></p>"


class TestExtractChaptersAndMeta:
    def test_alias_returns_same(self):
        text = "第一章\n\n正文。\n\n第二章\n\n正文。\n"
        a = split_novel_chapters(text)
        b = extract_chapters_and_meta(text)
        assert a == b
