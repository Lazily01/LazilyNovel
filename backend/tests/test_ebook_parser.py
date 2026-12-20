"""电子书解析测试：epub / mobi / azw3 → 结构化章节（零正则）。

用构造的最小 epub 验证：结构拆章不依赖正则、元信息提取、版权页过滤。
"""
from __future__ import annotations

import zipfile
import io

import pytest

from app.services.ebook_parser import parse_ebook


def _make_epub_bytes(
    chapters: list[tuple[str, str]],
    *,
    title: str = "测试书",
    author: str = "测试作者",
) -> bytes:
    """构造一个最小合法 epub（EPUB3 简化版）：每个章节一个 xhtml 文件。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        manifest_items = []
        spine_items = []
        for i, (chap_title, body) in enumerate(chapters):
            fname = f"part{i:04d}.xhtml"
            heading = f"<h1>{chap_title}</h1>" if chap_title else ""
            zf.writestr(
                f"OEBPS/{fname}",
                f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
                f"<head><title>{chap_title}</title></head>"
                f"<body>{heading}<p>{body}</p></body></html>",
            )
            manifest_items.append(
                f'<item id="c{i}" href="{fname}" media-type="application/xhtml+xml"/>'
            )
            spine_items.append(f'<itemref idref="c{i}"/>')
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
            'version="3.0" unique-identifier="uid"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f'<dc:title>{title}</dc:title><dc:creator>{author}</dc:creator>'
            "</metadata><manifest>"
            f"{''.join(manifest_items)}"
            "</manifest><spine>"
            f"{''.join(spine_items)}"
            "</spine></package>",
        )
    return buf.getvalue()


def test_parse_epub_structured_chapters():
    """epub 按 spine 结构拆章，无需正则。"""
    data = _make_epub_bytes(
        [("第一章 起", "这是第一段内容。"), ("第二章 承", "这是第二段内容。"), ("第三章 合", "这是第三段内容。")]
    )
    book = parse_ebook(data, ".epub")
    assert [c["title"] for c in book.chapters] == ["第一章 起", "第二章 承", "第三章 合"]
    assert "这是第一段内容" in book.chapters[0]["content"]
    assert "第一章 起" not in book.chapters[0]["content"]
    assert book.meta["title"] == "测试书"
    assert book.meta["author"] == "测试作者"


def test_parse_epub_skips_copyright_page():
    """版权页（短内容 + 版权关键词标题）应被过滤，不作为章节。"""
    data = _make_epub_bytes(
        [("版权信息", "版权所有，翻版必究。"), ("第一章 起", "这是正文内容。")]
    )
    book = parse_ebook(data, ".epub")
    assert [c["title"] for c in book.chapters] == ["第一章 起"]


def test_parse_epub_unsupported_suffix():
    """不支持的格式应抛 ValueError。"""
    with pytest.raises(ValueError):
        parse_ebook(b"whatever", ".docx")


def test_parse_epub_empty_book_returns_empty():
    """无法解析出章节时应返回空列表（由调用方决定报错文案）。"""
    book = parse_ebook(_make_epub_bytes([]), ".epub")
    assert book.chapters == []


def test_parse_epub_nested_blocks_are_not_duplicated():
    """父级 div 和子级 p 不能各自贡献一份相同正文。"""
    from bs4 import BeautifulSoup
    from app.services.ebook_parser import _extract_text

    soup = BeautifulSoup("<body><div><p>唯一的一段正文。</p></div></body>", "html.parser")
    assert _extract_text(soup) == "唯一的一段正文。"


def test_parse_epub_splits_nested_heading_sections():
    """同一 XHTML 中的 h1 大节和 h3 小节应拆成卷 + 独立章节。"""
    from types import SimpleNamespace
    from app.services.ebook_parser import _doc_to_chapters

    doc = SimpleNamespace(
        get_content=lambda: (
            "<html><body><h1>黄金时代</h1>"
            "<h3>一</h3><p>第一小节正文。</p>"
            "<h3>二</h3><p>第二小节正文。</p>"
            "</body></html>"
        )
    )
    chapters = _doc_to_chapters(doc)
    assert [chapter["title"] for chapter in chapters] == ["一", "二"]
    assert [chapter["volume_title"] for chapter in chapters] == ["黄金时代", "黄金时代"]
    assert chapters[0]["content"] == "第一小节正文。"
    assert chapters[1]["content"] == "第二小节正文。"


def test_parse_epub_keeps_chapter_with_publisher_footnote():
    """正文末尾的出版社脚注不能把正常章节误判为出版页。"""
    from types import SimpleNamespace
    from app.services.ebook_parser import _doc_to_chapters

    doc = SimpleNamespace(
        get_content=lambda: (
            "<html><body><h1>黄金时代</h1><h3>一</h3>"
            "<p>正文内容。</p><p>*收入王小波小说集（香港繁荣出版社）。</p>"
            "</body></html>"
        )
    )
    chapters = _doc_to_chapters(doc)
    assert len(chapters) == 1
    assert chapters[0]["title"] == "一"
    assert chapters[0]["volume_title"] == "黄金时代"


def test_parse_epub_single_non_chapter_heading_becomes_volume_and_chapter():
    """没有 h3 子标题的非章节大标题也要保留为一个卷下的单章。"""
    from types import SimpleNamespace
    from app.services.ebook_parser import _doc_to_chapters

    doc = SimpleNamespace(
        get_content=lambda: (
            "<html><body><h1>王二年表</h1>"
            "<p>王二年表正文。</p></body></html>"
        )
    )
    chapters = _doc_to_chapters(doc)
    assert chapters == [{
        "title": "王二年表",
        "content": "王二年表正文。",
        "volume_title": "王二年表",
    }]


def test_parse_epub_chapter_heading_does_not_create_volume():
    """单文件 h1 本身就是章节时，不应为每章额外创建一个卷。"""
    from types import SimpleNamespace
    from app.services.ebook_parser import _doc_to_chapters

    doc = SimpleNamespace(
        get_content=lambda: (
            "<html><body><h1>第一章 起</h1>"
            "<p>第一章正文。</p></body></html>"
        )
    )
    chapters = _doc_to_chapters(doc)
    assert chapters == [{"title": "第一章 起", "content": "第一章正文。"}]


def test_import_groups_explicit_volumes_and_txt_fallback():
    """EPUB 卷名按首次出现顺序分组，TXT 无卷信息仍归第一卷。"""
    from app.routers.stories.import_novel import _group_chapters_by_volume

    chapters = [
        {"title": "一", "content": "a", "volume_title": "黄金时代"},
        {"title": "二", "content": "b", "volume_title": "黄金时代"},
        {"title": "一", "content": "c", "volume_title": "三十而立"},
        {"title": "附记", "content": "d"},
    ]
    groups = _group_chapters_by_volume(chapters)
    assert [title for title, _ in groups] == ["黄金时代", "三十而立", "第一卷"]
    assert [[c["title"] for c in items] for _, items in groups] == [["一", "二"], ["一"], ["附记"]]

    txt_groups = _group_chapters_by_volume([{"title": "第一章", "content": "正文"}])
    assert [title for title, _ in txt_groups] == ["第一卷"]

    merged = _group_chapters_by_volume([
        {"title": "一", "content": "显式第一卷", "volume_title": "第一卷"},
        {"title": "二", "content": "未标卷章节"},
    ])
    assert [title for title, _ in merged] == ["第一卷"]
    assert [c["title"] for c in merged[0][1]] == ["一", "二"]


def test_parse_epub_plain_sentence_is_not_used_as_title():
    """没有标题标签时，正文短句不能被自动提升为章节标题。"""
    body = "离我们两步远处是一个冰洞，四周一个人都没有。" + ("这里是正文内容。" * 80)
    book = parse_ebook(_make_epub_bytes([("", body)]), ".epub")
    assert book.chapters[0]["title"] == "第1章"
    assert not book.chapters[0]["title"].startswith("离我们")
    assert book.chapters[0]["content"].count("离我们两步远处") == 1


def test_parse_epub_filters_guide_and_numbered_analysis_tail():
    """正文后的作者导读及其 1/2/3 分析页不应进入正文章节。"""
    chapters = [(title, "正文内容。") for title in ("一", "二", "三", "四", "五", "六", "七")]
    chapters.extend([
        ("在磨难和爱中成长", "赵桂莲 北京大学外国语学院俄语系教授、博士研究生导师。主要研究方向俄罗斯文学。"),
        ("1", "第一部分作品分析。"),
        ("2", "第二部分作品分析。"),
        ("3", "第三部分作品分析。"),
    ])
    book = parse_ebook(_make_epub_bytes(chapters), ".epub")
    assert [chapter["title"] for chapter in book.chapters] == ["一", "二", "三", "四", "五", "六", "七"]


def test_parse_mobi7_single_html_headings():
    """MOBI7 解包产物是单个 HTML：按居中短段落识别章节标题。"""
    html = (
        "<html><body>"
        "<p align='center'>版权信息</p><p align='center'>版权所有</p>"
        "<p align='center'>一</p><p>第一章内容。</p><p>继续。</p>"
        "<p align='center'>二</p><p>第二章内容。</p>"
        "</body></html>"
    )
    # 直接用 _parse_single_html 验证（不依赖 mobi 解包）
    from pathlib import Path
    import tempfile
    from app.services.ebook_parser import _parse_single_html

    with tempfile.NamedTemporaryFile(suffix=".html", mode="w", delete=False, encoding="utf-8") as f:
        f.write(html)
        tmp = f.name
    try:
        book = _parse_single_html(Path(tmp))
    finally:
        Path(tmp).unlink(missing_ok=True)

    titles = [c["title"] for c in book.chapters]
    assert titles == ["一", "二"], f"got {titles}"
    assert "第一章内容" in book.chapters[0]["content"]


def test_parse_epub_corrupt_raises():
    """损坏的 epub（非 zip）应抛异常，由路由层转成友好 400。"""
    import zipfile
    with pytest.raises((zipfile.BadZipFile, Exception)):
        parse_ebook(b"this is not a zip file at all", ".epub")
