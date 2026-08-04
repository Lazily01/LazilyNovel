"""全文搜索服务。在作品章节内做关键词搜索（中文友好）。"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger("services.search")


def _html_to_text(html: str) -> str:
    """HTML → 纯文本（与 import_export.py 中的实现一致）。"""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def search_chapters(
    db: Session,
    story_id: int,
    query: str,
    *,
    limit: int = 20,
) -> list[dict]:
    """在指定故事的所有章节中搜索关键词。

    返回匹配的章节列表，每个结果包含章节信息和匹配片段。
    中文字符串匹配（ILIKE）对中文可靠；PostgreSQL 的 tsvector 中文分词
    依赖 zhparser 等扩展，暂不引入，统一走 ILIKE。
    """
    if not query.strip():
        return []

    return _like_search(db, story_id, query, limit)


def _like_search(db: Session, story_id: int, query: str, limit: int) -> list[dict]:
    """ILIKE 搜索（SQLite / PostgreSQL 通用，对中文可靠）。"""
    from app.models.chapter import Chapter

    like_pattern = f"%{query}%"
    chapters = (
        db.query(Chapter)
        .filter(
            Chapter.story_id == story_id,
            Chapter.novel_content.ilike(like_pattern),
        )
        .order_by(Chapter.chapter_number)
        .limit(limit)
        .all()
    )

    results = []
    for ch in chapters:
        plain = _html_to_text(ch.novel_content or "")
        # 找到匹配位置，取前后文
        idx = plain.lower().find(query.lower())
        if idx == -1:
            snippet = plain[:200]
        else:
            start = max(0, idx - 40)
            end = min(len(plain), idx + len(query) + 80)
            snippet = plain[start:end]
            if start > 0:
                snippet = "…" + snippet
            if end < len(plain):
                snippet += "…"

        results.append({
            "id": ch.id,
            "chapter_number": ch.chapter_number,
            "title": ch.title or f"第{ch.chapter_number}章",
            "snippet": snippet[:300],
            "rank": 0.0,
        })
    return results
