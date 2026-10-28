"""全文搜索服务。在作品章节内做关键词搜索（中文友好）。"""
from __future__ import annotations

import re
from html import escape

from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger("services.search")

SNIPPET_CONTEXT_BEFORE = 30
SNIPPET_CONTEXT_AFTER = 70
SNIPPETS_PER_CHAPTER = 12


def _html_to_text(html: str) -> str:
    """HTML → 纯文本（统一实现，见 chapter_text.html_to_text）。"""
    from app.services.chapter_text import html_to_text

    return html_to_text(html)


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

    from shared.models.chapter import Chapter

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


def _replace_in_text_nodes(html: str, needle: str, replacement: str, max_count: int = 0) -> tuple[str, int]:
    """只在 HTML 文本节点内做大小写不敏感替换，不动标签与属性。

    max_count=0 表示不限制。返回 (新 HTML, 实际替换数)。
    不用正则做替换（replacement 里的 \\1 等会被解释成反向引用），
    逐处 find 替换；替换后指针前移，replacement 含 needle 也不会死循环。
    """
    if not html or not needle:
        return html, 0
    parts = re.split(r"(<[^>]*>)", html)
    low_needle = needle.lower()
    replacement = escape(replacement, quote=False)
    replaced = 0
    out: list[str] = []
    for part in parts:
        if not part or part.startswith("<"):
            out.append(part)
            continue
        text = part
        low = text.lower()
        pos = 0
        while True:
            idx = low.find(low_needle, pos)
            if idx == -1 or (max_count and replaced >= max_count):
                break
            text = text[:idx] + replacement + text[idx + len(needle):]
            low = text.lower()
            pos = idx + len(replacement)
            replaced += 1
        out.append(text)
    return "".join(out), replaced


def _count_in_html(html: str, needle: str) -> int:
    return _html_to_text(html).lower().count(needle.lower())


def replace_chapters(
    db: Session,
    story_id: int,
    query: str,
    replacement: str,
    *,
    mode: str = "all",
) -> dict:
    """在作品章节正文里查找替换（大小写不敏感，只在文本节点内动刀）。

    mode='next'：按章节号升序替换第一处命中（逐条替换，配合前端「替换」按钮连点）；
    mode='all'：一键替换全书所有命中。

    服务层只计算，不写库；返回 changed 明细由路由层落地（版本快照 + commit）。
    """
    from shared.models.chapter import Chapter

    needle = query.strip()
    if not needle:
        return {"done": False, "total_replaced": 0, "chapters": [], "changed": []}
    if any(ch in needle for ch in "<>&"):
        # 这些字符会把 HTML 实体/标签替换坏（如 &amp; 中的 &），不支持
        return {"done": False, "total_replaced": 0, "chapters": [], "changed": []}

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )

    changed: list[dict] = []
    for ch in chapters:
        new_html, n = _replace_in_text_nodes(
            ch.novel_content or "",
            needle,
            replacement,
            max_count=1 if mode == "next" else 0,
        )
        if not n:
            continue
        changed.append({
            "chapter_id": ch.id,
            "chapter_number": ch.chapter_number,
            "title": (ch.title or "").strip(),
            "replaced": n,
            "novel_content": new_html,
        })
        if mode == "next":
            break

    if not changed:
        return {"done": False, "total_replaced": 0, "chapters": [], "changed": []}

    total = sum(item["replaced"] for item in changed)
    result: dict = {
        "done": True,
        "total_replaced": total,
        "chapters": [
            {"chapter_id": item["chapter_id"], "chapter_number": item["chapter_number"], "replaced": item["replaced"]}
            for item in changed
        ],
        "changed": changed,
    }

    if mode == "next":
        first = changed[0]
        by_id = {ch.id: ch.novel_content or "" for ch in chapters}
        by_id[first["chapter_id"]] = first["novel_content"]
        result["chapter_id"] = first["chapter_id"]
        result["chapter_number"] = first["chapter_number"]
        result["title"] = first["title"]
        result["remaining"] = sum(_count_in_html(html, needle) for html in by_id.values())

    return result
