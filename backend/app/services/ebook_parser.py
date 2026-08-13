"""电子书解析：epub / mobi / azw3 → 结构化章节列表。

与 novel_split_service（txt 正则拆章）互补：电子书自带章节边界（spine/manifest），
不需要猜测，直接按文件结构拆章——比正则更可靠，也免去维护一堆正则模式。

解析链：
    .epub           → EbookLib 读 spine → 逐文件去 HTML 取正文
    .mobi / .azw3   → mobi 库解包 → 得到 epub → 同上

输出统一为章节列表，与 txt 拆章结果同构，下游（建库/建卷/图谱灌入）无感知。
"""
from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger("services.ebook_parser")

SUPPORTED_EBOOK_SUFFIXES = {".epub", ".mobi", ".azw3"}

# 解包后 epub 中需要跳过的非正文文件
_SKIP_NAME_KEYWORDS = (
    "cover", "toc", "nav", "titlepage", "colophon", "copyright", "dedication",
    "preface", "foreword", "introduction", "afterword", "appendix", "annotation",
    "annotations", "notes", "review", "guide", "frontmatter", "front-matter",
    "导读", "导言", "前言", "后记", "附录", "注释", "评论", "赏析", "出版说明",
    "出版信息", "作者简介", "内容简介", "译者序",
)
# 章节标题命中这些词 → 视为书页而非正文章节（版权/目录/后记等）
_SKIP_TITLE_KEYWORDS = (
    "版权", "目录", "封面", "序言", "致谢", "出版说明", "导读", "导言", "前言",
    "后记", "附录", "注释", "评论", "赏析", "分析", "出版", "译者", "作者简介",
    "内容简介",
)
# 版权/出版信息页特征（正文前的短文件，不作为章节）
_MAX_META_PAGE_CHARS = 400
_PUBLICATION_MARKERS = (
    "教授", "博士研究生导师", "研究方向", "出版社", "出版信息", "出版说明", "ISBN",
    "译者", "编者按", "文学评论", "作品赏析", "内容简介", "作者简介", "导读",
)

# 去 HTML 时保留的块级边界（段落、标题、列表项）
_BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "section", "article", "br"}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


@dataclass
class ParsedBook:
    """电子书解析结果：结构化章节 + 书籍元信息。"""

    chapters: list[dict] = field(default_factory=list)  # [{"title", "content", "volume_title"?}]
    meta: dict = field(default_factory=dict)            # {"title", "author", "description"}


def parse_ebook(data: bytes, suffix: str) -> ParsedBook:
    """按扩展名分发解析电子书。suffix 需带点号，如 ".epub" / ".azw3"。

    mobi / azw3 先解包成 epub 再走统一解析链。
    """
    suffix = suffix.lower()
    if suffix not in SUPPORTED_EBOOK_SUFFIXES:
        raise ValueError(f"不支持的电子书格式: {suffix}")

    if suffix == ".epub":
        return _parse_epub_bytes(data)

    # mobi / azw3：解包得到临时 epub 文件
    return _parse_mobi_family(data, suffix)


# ─── epub 解析 ────────────────────────────────────────


def _parse_epub_bytes(data: bytes) -> ParsedBook:
    """从 epub 字节流解析章节。用临时文件喂 EbookLib（其 API 面向文件路径）。"""
    with tempfile.NamedTemporaryFile(suffix=".epub", delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        return _parse_epub_path(tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def _parse_epub_path(path: str) -> ParsedBook:
    import ebooklib
    from ebooklib import epub as ebooklib_epub
    from ebooklib.epub import EpubHtml

    book = ebooklib_epub.read_epub(path)
    meta = _extract_metadata(book)

    # spine 定义真实阅读顺序；manifest 里按文件名取文档对象
    spine_idrefs = _spine_idrefs(book)
    docs_by_name = {
        Path(doc.get_name()).name: doc
        for doc in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)
        if isinstance(doc, EpubHtml)
    }

    chapters: list[dict] = []
    for idref in spine_idrefs:
        doc = _find_doc(book, docs_by_name, idref)
        if doc is None:
            continue
        if _is_skip_file(doc.get_name()):
            continue
        chapters.extend(_doc_to_chapters(doc))

    # spine 缺失/异常时兜底：按 manifest 顺序
    if not chapters:
        for name, doc in docs_by_name.items():
            if _is_skip_file(name):
                continue
            chapters.extend(_doc_to_chapters(doc))

    chapters = _trim_auxiliary_numbered_tail(chapters)
    for index, chapter in enumerate(chapters, start=1):
        if chapter.get("title") == "（无标题章节）":
            chapter["title"] = f"第{index}章"
    return ParsedBook(chapters=chapters, meta=meta)


def _spine_idrefs(book) -> list[str]:
    """读取 spine 的 idref 列表（EPUB2 是 [(idref, linear)]，EPUB3 是 [idref]）。"""
    idrefs: list[str] = []
    for item in book.spine or []:
        if isinstance(item, tuple):
            idrefs.append(item[0])
        elif isinstance(item, str):
            idrefs.append(item)
    return idrefs


def _find_doc(book, docs_by_name: dict, idref: str):
    """按 spine idref 定位文档：优先 manifest 匹配，其次文件名匹配。"""
    import ebooklib

    for doc in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        if doc.get_id() == idref or doc.id == idref:
            return doc
    return docs_by_name.get(f"{idref}.xhtml") or docs_by_name.get(f"{idref}.html")


def _is_skip_file(name: str) -> bool:
    """是否跳过该文件（封面/目录/版权页等非正文）。"""
    lowered = Path(name).stem.lower()
    return any(kw in lowered for kw in _SKIP_NAME_KEYWORDS)


def _doc_to_chapters(doc) -> list[dict]:
    """按 EPUB 文档里的标题层级拆出一个或多个章节。

    常见 EPUB 是“一文件一章”，但 Calibre 等工具会把一本作品的一个大节放在
    一个 XHTML 文件里，再用 h2/h3 标记真正的小节。本函数把最外层的非章节标题
    作为卷名，把下一级标题作为章名；没有子标题时，卷标题本身也作为一个单章。
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(doc.get_content(), "html.parser")
    leaf_blocks = _leaf_block_elements(soup)
    heading_entries = [
        (index, element, int(element.name[1]))
        for index, element in enumerate(leaf_blocks)
        if element.name in _HEADING_TAGS and element.get_text(strip=True)
    ]

    if heading_entries:
        root_level = min(level for _, _, level in heading_entries)
        root_entries = [entry for entry in heading_entries if entry[2] == root_level]
        chapters: list[dict] = []

        for root_index, (root_pos, root_node, _) in enumerate(root_entries):
            root_end = root_entries[root_index + 1][0] if root_index + 1 < len(root_entries) else len(leaf_blocks)
            child_entries = [
                entry for entry in heading_entries
                if root_pos < entry[0] < root_end and entry[2] > root_level
            ]

            if child_entries:
                child_level = min(level for _, _, level in child_entries)
                split_entries = [entry for entry in child_entries if entry[2] == child_level]
                parent_title = _clean_title(root_node.get_text())[:80]
                volume_title = parent_title if _looks_like_volume_title(parent_title) else ""
                for child_pos, child_node, _ in split_entries:
                    section_end = root_end
                    for next_pos, _, next_level in heading_entries:
                        if next_pos <= child_pos or next_pos >= root_end:
                            continue
                        if next_level <= child_level:
                            section_end = next_pos
                            break
                    content = _text_from_leaf_blocks(leaf_blocks[child_pos + 1:section_end])
                    title = _clean_title(child_node.get_text())[:80]
                    chapter = _build_chapter(title, content, has_title=True)
                    if chapter is not None:
                        if volume_title:
                            chapter["volume_title"] = volume_title
                        chapters.append(chapter)
            else:
                content = _text_from_leaf_blocks(leaf_blocks[root_pos + 1:root_end])
                title = _clean_title(root_node.get_text())[:80]
                chapter = _build_chapter(title, content, has_title=True)
                if chapter is not None:
                    if _looks_like_volume_title(title):
                        chapter["volume_title"] = title
                    chapters.append(chapter)

        return chapters

    # 没有标题标签时，普通 p 只有在满足明确的章节模式时才采纳。
    # 不能把任意短正文句当标题，否则小说开头常会被截成一个“章节”。
    title = None
    title_node = None
    for tag in ("h1", "h2", "h3", "h4"):
        el = soup.find(tag)
        if el and el.get_text().strip():
            title = _clean_title(el.get_text())[:80]
            title_node = el
            break
    if not title:
        for el in soup.find_all("p"):
            text = _clean_title(el.get_text())
            if text and _looks_like_chapter_title(text):
                title = text[:80]
                title_node = el
                break

    content = _extract_text(soup, excluded={title_node} if title_node is not None else None)
    chapter = _build_chapter(title, content, has_title=title is not None)
    return [chapter] if chapter is not None else []


def _doc_to_chapter(doc) -> dict | None:
    """兼容旧调用方：返回文档拆出的第一个章节。"""
    chapters = _doc_to_chapters(doc)
    return chapters[0] if chapters else None


def _build_chapter(title: str | None, content: str, *, has_title: bool) -> dict | None:
    """应用正文存在性、短元数据页和出版页过滤。"""
    if not content:
        return None
    # 版权/空白页：太短且无标题，跳过。
    if not has_title and len(content) < _MAX_META_PAGE_CHARS:
        return None
    # 标题或正文命中出版/导读特征 → 跳过。后置评论页经常没有“导读”标题，
    # 但会出现“教授/研究方向/出版社”等稳定元信息。
    if _is_non_novel_page(title, content):
        return None

    return {"title": title or "（无标题章节）", "content": content}


def _clean_title(text: str) -> str:
    """折叠标题中的普通/全角空白，便于模式识别和展示。"""
    return " ".join(text.split())


_EPUB_CHAPTER_TITLE_RE = re.compile(
    r"^(?:"
    r"第\s*[零一二三四五六七八九十百千万\d]+\s*[章节回卷部集篇](?:[\s　].*)?"
    r"|(?:序章|楔子|引子|终章|尾声|大结局|后记|番外[零一二三四五六七八九十百千万\d]*)"
    r"|(?:Chapter|CHAPTER)\s+\d+(?:[\s.:、)）].*)?"
    r"|\d{1,4}(?:[.、)）][\s\S]*|$)"
    r"|[一二三四五六七八九十百千万]{1,4}(?:(?:[、.．：:][\s\S]*)|(?:[\s　]+[\s\S]*))?"
    r")$"
)


def _looks_like_chapter_title(text: str) -> bool:
    """判断普通段落是否足够像章节标题，避免正文短句误判。"""
    normalized = _clean_title(text)
    if not normalized or len(normalized) > 80:
        return False
    return bool(_EPUB_CHAPTER_TITLE_RE.fullmatch(normalized))


def _title_looks_like_chapter(title: str | None) -> bool:
    """判断标题本身是否带有章节编号（支持“大节 · 小节”形式）。"""
    if not title:
        return False
    suffix = title.rsplit("·", 1)[-1].strip()
    return _looks_like_chapter_title(suffix)


def _looks_like_volume_title(title: str | None) -> bool:
    """判断标题是否更像卷/部标题，而不是普通章节标题。

    电子书常把“第一卷”也写成 h1，因此不能只用“是否匹配章节正则”判断。
    只要标题明确以卷、部、集、篇开头，或完全不像章节标题，就作为卷名。
    """
    normalized = _clean_title(title or "")
    if not normalized:
        return False
    unit_pattern = r"[零一二三四五六七八九十百千万\d]+"
    if re.match(rf"^第\s*{unit_pattern}\s*[卷部集篇](?:[\s　].*)?$", normalized):
        return True
    if re.match(rf"^{unit_pattern}\s*[卷部集篇](?:[\s　].*)?$", normalized):
        return True
    return not _looks_like_chapter_title(normalized)


def _is_non_novel_page(title: str | None, content: str) -> bool:
    """过滤版权、导读、评论等非正文章节页。"""
    if title and any(keyword in title for keyword in _SKIP_TITLE_KEYWORDS):
        return True

    # 只看正文开头，避免章节末尾正常的出版脚注触发过滤。
    sample = content[:1000]
    marker_hits = sum(1 for marker in _PUBLICATION_MARKERS if marker in sample)
    strong_hits = sum(1 for marker in ("ISBN", "研究方向", "出版社", "博士研究生导师") if marker in sample)
    # 出版/评论页通常篇幅不长；分析页即使几千字，也会有至少两个稳定出版特征。
    if marker_hits >= 2:
        return True
    if strong_hits >= 1 and len(content) <= 5000 and not _title_looks_like_chapter(title):
        return True
    return False


def _leaf_block_elements(soup) -> list:
    """返回文档顺序中的块级叶子节点，避免父容器与子段落重复。"""
    for br in soup.find_all("br"):
        br.replace_with("\n")
    elements = []
    for el in soup.find_all(_BLOCK_TAGS):
        if el.name == "br":
            continue
        if el.find(list(_BLOCK_TAGS)) is not None:
            continue
        elements.append(el)
    return elements


def _text_from_leaf_blocks(elements: list, *, excluded: set | None = None) -> str:
    """把块级叶子节点转为段落文本，并忽略标题节点。"""
    paragraphs: list[str] = []
    excluded = excluded or set()
    for el in elements:
        # 只取没有更深块级节点的叶子，避免 <div><p>正文</p></div> 同时产出两份正文。
        if el in excluded or any(parent in excluded for parent in el.parents):
            continue
        if el.name in _HEADING_TAGS:
            continue
        text = el.get_text(" ", strip=True)
        if text and (not paragraphs or text != paragraphs[-1]):
            paragraphs.append(text)
    return "\n\n".join(paragraphs)


def _extract_text(soup, *, excluded: set | None = None) -> str:
    """从 BeautifulSoup 文档提取纯文本：块级标签转段落，其余标签剥掉。"""
    paragraphs = _text_from_leaf_blocks(_leaf_block_elements(soup), excluded=excluded)
    if not paragraphs:
        # 无块级标签的裸文本
        text = soup.get_text(" ", strip=True)
        return text if text else ""
    return paragraphs


def _trim_auxiliary_numbered_tail(chapters: list[dict]) -> list[dict]:
    """去掉正文结束后重新从阿拉伯数字 1 开始的评论/导读尾页。

    一些出版 EPUB 会把正文后的赏析拆成“1/2/3”几个页面，且正文前面已经有
    连续的中文数字章节。只有在前面至少四个章节都是中文数字标题时才触发，
    以免误伤普通的单章数字标题。
    """
    def simple_title(title: str) -> str:
        # 层级拆章会生成“大节 · 小节”，尾部分析页判断只需要小节部分。
        return title.rsplit("·", 1)[-1].strip()

    for start, chapter in enumerate(chapters):
        if not re.fullmatch(r"\d{1,3}", simple_title(chapter.get("title", ""))):
            continue
        if simple_title(chapter["title"]) != "1" or start < 4:
            continue
        previous = chapters[start - 4:start]
        if not all(re.fullmatch(r"[一二三四五六七八九十百千万]{1,4}", simple_title(c.get("title", ""))) for c in previous):
            continue
        tail = chapters[start:]
        tail_text = "".join(c.get("content", "")[:3000] for c in tail)
        looks_like_commentary = any(marker in tail_text for marker in ("作品", "小说", "主人公", "文学", "分析", "研究"))
        if (
            len(tail) >= 2
            and all(re.fullmatch(r"\d{1,3}", simple_title(c.get("title", ""))) for c in tail)
            and looks_like_commentary
        ):
            logger.info("过滤正文后的数字评论页：start=%s count=%s", start, len(tail))
            return chapters[:start]
    return chapters


# ─── mobi / azw3 解析 ─────────────────────────────────


def _parse_mobi_family(data: bytes, suffix: str) -> ParsedBook:
    """mobi / azw3：用 mobi 库解包，再按解包产物分流解析。

    mobi.extract 按文件存在性依次返回：mobi8/*.epub → mobi7/book.html → *.001.pdf。
    - epub → 走统一 epub 解析链（KF8/azw3 通常落这里）
    - html → MOBI7 老格式：整本单文件 HTML，按标题切分章节
    - pdf → 不支持，抛错
    mobi.extract 会创建临时目录，必须清理（库本身不负责）。
    """
    import mobi

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    tempdir: str | None = None
    try:
        tempdir, extracted = mobi.extract(tmp_path)
        extracted_path = Path(extracted)
        if extracted_path.suffix.lower() == ".epub":
            return _parse_epub_path(str(extracted_path))
        if extracted_path.suffix.lower() in (".html", ".htm"):
            return _parse_single_html(extracted_path)
        raise ValueError(f"mobi 解包产物不支持：{extracted_path.suffix}")
    finally:
        Path(tmp_path).unlink(missing_ok=True)
        if tempdir:
            shutil.rmtree(tempdir, ignore_errors=True)


def _parse_single_html(path: Path) -> ParsedBook:
    """MOBI7 老格式：整本书一个 HTML 文件，按标题切分章节。

    优先 h1-h3 标题；MOBI7 常见"居中短段落"（align=center）作章节标题；
    都无结构时退化为整本一章。
    """
    from bs4 import BeautifulSoup

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        soup = BeautifulSoup(f.read(), "html.parser")

    headings = list(soup.find_all(["h1", "h2", "h3"]))
    if not headings:
        # MOBI7：章节标题常是居中的短段落（align="center"、文本 ≤6 字）
        headings = [
            p for p in soup.find_all("p")
            if _is_mobi7_heading(p)
        ]

    chapters: list[dict] = []
    if headings:
        for i, heading in enumerate(headings):
            title = heading.get_text().strip()[:80]
            next_heading = headings[i + 1] if i + 1 < len(headings) else None
            content_parts: list[str] = []
            # 当前标题到下一个标题之间的内容
            node = heading.find_next_sibling()
            while node is not None and node is not next_heading:
                if node.name in _BLOCK_TAGS:
                    text = node.get_text(" ", strip=True)
                    if text:
                        content_parts.append(text)
                node = node.find_next_sibling()
            content = "\n\n".join(content_parts).strip()
            if content and not any(kw in title for kw in _SKIP_TITLE_KEYWORDS):
                chapters.append({"title": title, "content": content})
    else:
        # 无标题结构：整本作为一章
        content = _extract_text(soup)
        if content:
            chapters.append({"title": "全书", "content": content})

    return ParsedBook(chapters=chapters, meta={})


def _is_mobi7_heading(p) -> bool:
    """MOBI7 章节标题特征：居中（align=center）+ 短文本（≤6 字）+ 非书页关键词。"""
    text = p.get_text().strip()
    if not text or len(text) > 6:
        return False
    align = str(p.get("align", "")).lower()
    if align != "center":
        return False
    return not any(kw in text for kw in _SKIP_TITLE_KEYWORDS + ("作者", "译者"))


# ─── 元信息提取 ───────────────────────────────────────


def _extract_metadata(book) -> dict:
    """从 epub 元数据提取书名/作者/简介。结构与 txt 拆章的 metadata 对齐。

    ebooklib 的 get_metadata 返回 [(value, attributes)]，取 value 即可。
    """
    meta: dict = {}
    try:
        title = book.get_metadata("DC", "title")
        if title:
            value = title[0][0] if isinstance(title[0], tuple) else title[0]
            meta["title"] = str(value).strip()[:120]
    except Exception:
        pass
    try:
        creator = book.get_metadata("DC", "creator")
        if creator:
            value = creator[0][0] if isinstance(creator[0], tuple) else creator[0]
            meta["author"] = str(value).strip()[:60]
    except Exception:
        pass
    try:
        description = book.get_metadata("DC", "description")
        if description:
            value = description[0][0] if isinstance(description[0], tuple) else description[0]
            meta["description"] = str(value).strip()[:2000]
    except Exception:
        pass
    return meta
