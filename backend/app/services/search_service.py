"""全文搜索服务。使用 PostgreSQL tsvector + tsquery 对章节内容做全文索引。"""
from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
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
    PostgreSQL 使用 tsvector GIN 索引；SQLite 回退到 LIKE 搜索。
    """
    if not query.strip():
        return []


    if settings.is_sqlite:
        return _sqlite_search(db, story_id, query, limit)

    return _pg_search(db, story_id, query, limit)


def _pg_search(db: Session, story_id: int, query: str, limit: int) -> list[dict]:
    """PostgreSQL 全文搜索。"""
    # 将中文查询拆成词，用 & 连接（AND 语义）
    terms = _tokenize_query(query)
    if not terms:
        return []

    tsquery = " & ".join(terms)
    sql = text("""
        SELECT
            c.id,
            c.chapter_number,
            c.title,
            c.novel_content,
            ts_rank(
                to_tsvector('simple', coalesce(c.novel_content, '')),
                to_tsquery('simple', :query)
            ) AS rank,
            ts_headline(
                'simple',
                coalesce(c.novel_content, ''),
                to_tsquery('simple', :query),
                'MaxWords=40, MinWords=15, ShortWord=2, MaxFragments=3, FragmentDelimiter=…'
            ) AS snippet
        FROM chapters c
        WHERE c.story_id = :story_id
          AND to_tsvector('simple', coalesce(c.novel_content, '')) @@ to_tsquery('simple', :query)
        ORDER BY rank DESC
        LIMIT :limit
    """)

    result = db.execute(sql, {
        "query": tsquery,
        "story_id": story_id,
        "limit": limit,
    }).mappings().all()

    return [
        {
            "id": r["id"],
            "chapter_number": r["chapter_number"],
            "title": r["title"] or f"第{r['chapter_number']}章",
            "snippet": _html_to_text(r["snippet"] or "")[:300],
            "rank": float(r["rank"]),
        }
        for r in result
    ]


def _sqlite_search(db: Session, story_id: int, query: str, limit: int) -> list[dict]:
    """SQLite 回退：LIKE 搜索。"""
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


def _tokenize_query(query: str) -> list[str]:
    """将中文查询字符串拆成 token（按字符拆分，用于 PostgreSQL tsquery）。"""
    # 保留中文、英文、数字
    q = query.strip()
    # 按空格和标点拆分
    tokens = re.findall(r"[\w一-鿿]+", q)
    # 过滤太短的 token
    return [t for t in tokens if len(t) >= 1]