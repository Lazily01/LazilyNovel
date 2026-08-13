"""全文搜索服务。在作品章节内做关键词搜索（中文友好）。"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger("services.search")

SNIPPET_CONTEXT_BEFORE = 40
SNIPPET_CONTEXT_AFTER = 120
SNIPPETS_PER_CHAPTER = 3


def _html_to_text(html: str) -> str:
    """HTML → 纯文本（与 import_export.py 中的实现一致）。"""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _find_all(haystack: str, needle: str) -> list[int]:
    """大小写不敏感地找出 needle 在 haystack 中的所有命中位置。"""
    hay = haystack.lower()
    nd = needle.lower()
    positions: list[int] = []
    start = 0
    while True:
        idx = hay.find(nd, start)
        if idx == -1:
            break
        positions.append(idx)
        start = idx + max(1, len(nd))
    return positions


def _make_snippets(plain: str, positions: list[int]) -> list[str]:
    snippets: list[str] = []
    last_end = -1
    for idx in positions:
        start = max(0, idx - SNIPPET_CONTEXT_BEFORE)
        end = min(len(plain), idx + SNIPPET_CONTEXT_AFTER)
        if start < last_end:
            continue  # 与前一个片段重叠，跳过避免重复展示
        snippet = plain[start:end]
        if start > 0:
            snippet = "…" + snippet
        if end < len(plain):
            snippet += "…"
        snippets.append(snippet)
        last_end = end
        if len(snippets) >= SNIPPETS_PER_CHAPTER:
            break
    return snippets


def search_chapters(
    db: Session,
    story_id: int,
    query: str,
    *,
    limit: int = 20,
) -> list[dict]:
    """在指定故事的所有章节中搜索关键词（标题 + 正文）。

    - 空格分隔的词全部命中才算匹配（AND 语义）
    - 每章返回最多 SNIPPETS_PER_CHAPTER 个命中片段
    - 按命中次数降序，同数按章节号升序
    """
    terms = [t for t in re.split(r"\s+", query.strip()) if t]
    if not terms:
        return []

    from app.models.chapter import Chapter

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )

    results: list[dict] = []
    for ch in chapters:
        plain = _html_to_text(ch.novel_content or "")
        title = (ch.title or "").strip()

        hit_count = 0
        positions: list[int] = []
        for term in terms:
            title_hits = _find_all(title, term)
            content_hits = _find_all(plain, term)
            if not title_hits and not content_hits:
                break  # 该词无命中 → 整章不匹配
            hit_count += len(title_hits) + len(content_hits)
            positions.extend(content_hits)
        else:
            results.append({
                "id": ch.id,
                "chapter_number": ch.chapter_number,
                "title": title,
                "hit_count": hit_count,
                "snippets": _make_snippets(plain, sorted(set(positions))),
            })

    results.sort(key=lambda r: (-r["hit_count"], r["chapter_number"]))
    return results[:limit]
