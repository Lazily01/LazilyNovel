"""Data access layer for chapter reading and user state."""

from sqlalchemy import text

from src.db import main_app_bridge
from src.db.database import get_connection, row_to_dict


# ─── 旧路径:analyzer chapters 直读(仅用于 legacy analyzer novel,如预烤 sample)───
# 主应用故事走 main_app_bridge 读 Postgres;novel_id 不是 int 的视为 legacy。


def _legacy_row(row) -> dict:
    """legacy 章节行:is_excluded 布尔归一为 0/1 保持响应契约。"""
    d = dict(row._mapping)
    d["is_excluded"] = 1 if d.get("is_excluded") else 0
    return d


async def _legacy_list_chapters(novel_id: str) -> list[dict]:
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, novel_id, chapter_num, volume_num, volume_title,
                       title, content, word_count, analysis_status, analyzed_at, is_excluded
                FROM analyzer_chapters
                WHERE novel_id = :novel_id
                ORDER BY chapter_num
                """
            ),
            {"novel_id": novel_id},
        )
        return [_legacy_row(row) for row in result.fetchall()]
    finally:
        await conn.close()


async def _legacy_get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, novel_id, chapter_num, volume_num, volume_title,
                       title, content, word_count, analysis_status, analyzed_at, is_excluded
                FROM analyzer_chapters
                WHERE novel_id = :novel_id AND chapter_num = :chapter_num
                """
            ),
            {"novel_id": novel_id, "chapter_num": chapter_num},
        )
        row = result.fetchone()
        return _legacy_row(row) if row else None
    finally:
        await conn.close()


async def list_chapters(novel_id: str) -> list[dict]:
    """List all chapters for a novel with analysis status and volume info.

    主应用故事:章节列表来自 Postgres,分析状态来自 analyzer(若无行=未分析)。
    legacy novel(novel_id 非 int):analyzer 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return await _legacy_list_chapters(novel_id)

    pg_chapters = await main_app_bridge.fetch_chapters(story_id)
    if not pg_chapters:
        return []

    # 拉 analyzer 侧分析状态(chapter_num -> row)
    state_by_num: dict[int, dict] = {}
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT chapter_num, analysis_status, analyzed_at, is_excluded
                FROM analyzer_chapters
                WHERE novel_id = :novel_id
                """
            ),
            {"novel_id": novel_id},
        )
        for row in result.fetchall():
            d = dict(row._mapping)
            state_by_num[d["chapter_num"]] = d
    finally:
        await conn.close()

    out: list[dict] = []
    for pg in pg_chapters:
        num = pg["chapter_number"]
        st = state_by_num.get(num)
        out.append(
            {
                "id": None,  # 未分析的章没有 analyzer 行;分析时 ensure
                "novel_id": novel_id,
                "chapter_num": num,
                "volume_num": pg.get("volume_number"),
                "volume_title": pg.get("volume_title"),
                "title": pg.get("title") or "",
                "content": "",  # 列表不返正文;用 get_chapter_content 取
                "word_count": len(main_app_bridge.html_to_plain(pg.get("novel_content"))),
                "analysis_status": st["analysis_status"] if st else "pending",
                "analyzed_at": st["analyzed_at"] if st else None,
                "is_excluded": 1 if (st and st["is_excluded"]) else 0,
            }
        )
    return out


async def _ensure_chapter_row(
    novel_id: str, story_id: int, pg: dict
) -> dict:
    """确保 analyzer chapters 行存在(供 chapter_facts 引用 + 存分析状态)。

    正文不写入 analyzer(content 留 NULL)。返回含 id 的完整行(正文取自 Postgres)。
    """
    from src.db import novel_store  # 延迟引入避免循环

    # 先确保 novels 行存在(chapters.novel_id REFERENCES novels(id))
    await novel_store.ensure_novel_row(novel_id)

    content_plain = main_app_bridge.html_to_plain(pg.get("novel_content"))
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """
                INSERT INTO analyzer_chapters
                    (novel_id, chapter_num, volume_num, volume_title, title, content,
                     word_count, analysis_status, is_excluded)
                VALUES (:novel_id, :chapter_num, :volume_num, :volume_title, :title, NULL,
                        :word_count, 'pending', FALSE)
                ON CONFLICT (novel_id, chapter_num) DO NOTHING
                """
            ),
            {
                "novel_id": novel_id,
                "chapter_num": pg["chapter_number"],
                "volume_num": pg.get("volume_number"),
                "volume_title": pg.get("volume_title"),
                "title": pg.get("title") or "",
                "word_count": len(content_plain),
            },
        )
        await conn.commit()
        result = await conn.execute(
            text(
                """
                SELECT id, novel_id, chapter_num, volume_num, volume_title, title,
                       word_count, analysis_status, analyzed_at, is_excluded
                FROM analyzer_chapters
                WHERE novel_id = :novel_id AND chapter_num = :chapter_num
                """
            ),
            {"novel_id": novel_id, "chapter_num": pg["chapter_number"]},
        )
        row = result.fetchone()
    finally:
        await conn.close()

    d = dict(row._mapping) if row else {}
    d["content"] = content_plain  # 正文来自 Postgres(live)
    return d


async def get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    """Get a single chapter's full content + analysis state.

    主应用故事:正文来自 Postgres(现剥纯文本),分析状态来自 analyzer。
    legacy novel:analyzer 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return await _legacy_get_chapter_content(novel_id, chapter_num)

    pg = await main_app_bridge.fetch_chapter(story_id, chapter_num)
    if not pg:
        return None

    # 确保 analyzer 行存在(chapter_facts FK + 状态),再返回带 id 的行
    return await _ensure_chapter_row(novel_id, story_id, pg)


async def get_chapter_entities(novel_id: str, chapter_num: int) -> list[dict]:
    """Get entity names from a chapter's ChapterFact for highlighting."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT cf.fact_json
                FROM analyzer_chapter_facts cf
                JOIN analyzer_chapters c ON cf.chapter_id = c.id AND cf.novel_id = c.novel_id
                WHERE c.novel_id = :novel_id AND c.chapter_num = :chapter_num
                """
            ),
            {"novel_id": novel_id, "chapter_num": chapter_num},
        )
        row = result.fetchone()
        if not row:
            return []

        fact = row[0]
        entities: list[dict] = []

        for ch in fact.get("characters", []):
            if ch.get("name"):
                entities.append({"name": ch["name"], "type": "person"})
            # Include aliases for highlighting (猢狲→孙悟空, 行者→孙行者, etc.)
            for alias in ch.get("new_aliases", []):
                if alias and len(alias) >= 2:
                    entities.append({"name": alias, "type": "person"})

        for loc in fact.get("locations", []):
            if loc.get("name"):
                entities.append({"name": loc["name"], "type": "location"})

        for ie in fact.get("item_events", []):
            if ie.get("item_name"):
                entities.append({"name": ie["item_name"], "type": "item"})

        for oe in fact.get("org_events", []):
            if oe.get("org_name"):
                entities.append({"name": oe["org_name"], "type": "org"})

        for nc in fact.get("new_concepts", []):
            if nc.get("name"):
                entities.append({"name": nc["name"], "type": "concept"})

        # Also extract person names from event participants and
        # location names from event locations (LLM sometimes puts
        # entities only in events instead of the dedicated arrays)
        for ev in fact.get("events", []):
            for p in ev.get("participants", []):
                if p:
                    entities.append({"name": p, "type": "person"})
            loc = ev.get("location")
            # Skip compound locations like "山村/七玄门" or "山村→城镇"
            if loc and "/" not in loc and "→" not in loc and "(" not in loc:
                entities.append({"name": loc, "type": "location"})

        # Also extract person names from relationship facts
        for rel in fact.get("relationships", []):
            if rel.get("person_a"):
                entities.append({"name": rel["person_a"], "type": "person"})
            if rel.get("person_b"):
                entities.append({"name": rel["person_b"], "type": "person"})

        # Enrich with global alias_map: for each person in this chapter,
        # add all their known aliases from across the entire novel.
        # This ensures "猴王" (from ch2+) is highlighted in ch1 where
        # the character appears as "石猴" with only "美猴王"/"孙悟空" as local aliases.
        try:
            from src.services.alias_resolver import build_alias_map

            alias_map = await build_alias_map(novel_id)
            # Build reverse map: canonical → all aliases
            canon_to_aliases: dict[str, set[str]] = {}
            for alias, canon in alias_map.items():
                canon_to_aliases.setdefault(canon, set()).add(alias)

            chapter_person_names = {
                e["name"] for e in entities if e["type"] == "person"
            }
            extra_aliases: list[dict] = []
            for person_name in chapter_person_names:
                canonical = alias_map.get(person_name, person_name)
                for alias in canon_to_aliases.get(canonical, set()):
                    if len(alias) >= 2:
                        extra_aliases.append({"name": alias, "type": "person"})
            entities.extend(extra_aliases)
        except Exception:
            pass  # Non-fatal: global aliases are a nice-to-have

        # For disambiguated entities (e.g., "傲来国·樵夫"), also add the
        # base name ("樵夫") so the original text word gets highlighted.
        # The base name carries a `canonical` field pointing to the full
        # disambiguated name, so clicks resolve to the correct entity card.
        extra_base: list[dict] = []
        for e in entities:
            name = e["name"]
            if "·" in name:
                base = name.split("·", 1)[1]
                if len(base) >= 2:
                    extra_base.append({
                        "name": base,
                        "type": e["type"],
                        "canonical": name,
                    })
        entities.extend(extra_base)

        # Deduplicate by (name, type)
        seen: set[tuple[str, str]] = set()
        unique: list[dict] = []
        for e in entities:
            key = (e["name"], e["type"])
            if key not in seen:
                seen.add(key)
                unique.append(e)

        return unique
    finally:
        await conn.close()


async def get_user_state(novel_id: str) -> dict | None:
    """Get the user's reading state for a novel."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT novel_id, last_chapter, scroll_position, chapter_range, updated_at
                FROM analyzer_user_state
                WHERE novel_id = :novel_id
                """
            ),
            {"novel_id": novel_id},
        )
        return row_to_dict(result.fetchone())
    finally:
        await conn.close()


async def search_chapters(
    novel_id: str, query: str, limit: int = 50
) -> list[dict]:
    """Full-text search across all chapters of a novel.

    主应用故事:在 Postgres 章节正文(现剥纯文本)里搜。
    legacy novel:analyzer ILIKE。
    """
    if not query:
        return []
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        # legacy 路径(ILIKE 保持与原 SQLite LIKE 一致的 ASCII 大小写不敏感)
        conn = await get_connection()
        try:
            pattern = f"%{query}%"
            result = await conn.execute(
                text(
                    """
                    SELECT chapter_num, title, content
                    FROM analyzer_chapters
                    WHERE novel_id = :novel_id AND content ILIKE :pattern
                    ORDER BY chapter_num
                    LIMIT :limit
                    """
                ),
                {"novel_id": novel_id, "pattern": pattern, "limit": limit},
            )
            rows = result.fetchall()
        finally:
            await conn.close()
    else:
        pg_chapters = await main_app_bridge.fetch_chapters(story_id)
        q_lower = query.lower()
        matched = []
        for pg in pg_chapters:
            content = main_app_bridge.html_to_plain(pg.get("novel_content"))
            idx = content.lower().find(q_lower)
            if idx < 0:
                continue
            start = max(0, idx - 50)
            end = min(len(content), idx + len(query) + 50)
            snippet = content[start:end]
            if start > 0:
                snippet = "..." + snippet
            if end < len(content):
                snippet = snippet + "..."
            matched.append(
                {"chapter_num": pg["chapter_number"], "title": pg.get("title") or "", "snippet": snippet}
            )
            if len(matched) >= limit:
                break
        return matched

    results: list[dict] = []
    for row in rows:
        content: str = row[2]
        idx = content.lower().find(query.lower())
        if idx < 0:
            continue
        start = max(0, idx - 50)
        end = min(len(content), idx + len(query) + 50)
        snippet = content[start:end]
        if start > 0:
            snippet = "..." + snippet
        if end < len(content):
            snippet = snippet + "..."
        results.append(
            {"chapter_num": row[0], "title": row[1], "snippet": snippet}
        )
    return results


async def save_user_state(
    novel_id: str,
    last_chapter: int,
    scroll_position: float = 0.0,
    chapter_range: str | None = None,
) -> None:
    """Save or update the user's reading state."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """
                INSERT INTO analyzer_user_state (novel_id, last_chapter, scroll_position, chapter_range, updated_at)
                VALUES (:novel_id, :last_chapter, :scroll_position, :chapter_range, NOW())
                ON CONFLICT (novel_id) DO UPDATE SET
                    last_chapter = EXCLUDED.last_chapter,
                    scroll_position = EXCLUDED.scroll_position,
                    chapter_range = EXCLUDED.chapter_range,
                    updated_at = NOW()
                """
            ),
            {
                "novel_id": novel_id,
                "last_chapter": last_chapter,
                "scroll_position": scroll_position,
                "chapter_range": chapter_range,
            },
        )
        await conn.commit()
    finally:
        await conn.close()


async def set_chapters_excluded(
    novel_id: str,
    chapter_nums: list[int],
    excluded: bool,
) -> None:
    """Batch set is_excluded for specified chapters.

    When restoring (excluded=False), also resets analysis_status to 'pending'
    so the chapters can be re-analyzed.
    """
    if not chapter_nums:
        return
    conn = await get_connection()
    try:
        nums = {f"num{i}": n for i, n in enumerate(chapter_nums)}
        placeholders = ", ".join(f":{k}" for k in nums)
        params = {"novel_id": novel_id, **nums}
        if excluded:
            await conn.execute(
                text(
                    f"""
                    UPDATE analyzer_chapters SET is_excluded = TRUE
                    WHERE novel_id = :novel_id AND chapter_num IN ({placeholders})
                    """
                ),
                params,
            )
        else:
            await conn.execute(
                text(
                    f"""
                    UPDATE analyzer_chapters SET is_excluded = FALSE,
                        analysis_status = 'pending', analyzed_at = NULL
                    WHERE novel_id = :novel_id AND chapter_num IN ({placeholders})
                    """
                ),
                params,
            )
        await conn.commit()
    finally:
        await conn.close()


async def get_bookmarks(novel_id: str) -> list[dict]:
    """List all bookmarks for a novel."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, novel_id, chapter_num, scroll_position, note, created_at
                FROM analyzer_bookmarks
                WHERE novel_id = :novel_id
                ORDER BY created_at DESC
                """
            ),
            {"novel_id": novel_id},
        )
        return [dict(row._mapping) for row in result.fetchall()]
    finally:
        await conn.close()


async def add_bookmark(
    novel_id: str,
    chapter_num: int,
    scroll_position: float = 0.0,
    note: str = "",
) -> dict:
    """Add a bookmark. Returns the created bookmark."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                INSERT INTO analyzer_bookmarks (novel_id, chapter_num, scroll_position, note)
                VALUES (:novel_id, :chapter_num, :scroll_position, :note)
                RETURNING id
                """
            ),
            {
                "novel_id": novel_id,
                "chapter_num": chapter_num,
                "scroll_position": round(scroll_position, 4),
                "note": note,
            },
        )
        bookmark_id = result.scalar_one()
        await conn.commit()
        result2 = await conn.execute(
            text(
                "SELECT id, novel_id, chapter_num, scroll_position, note, created_at "
                "FROM analyzer_bookmarks WHERE id = :id"
            ),
            {"id": bookmark_id},
        )
        return row_to_dict(result2.fetchone()) or {}
    finally:
        await conn.close()


async def delete_bookmark(bookmark_id: int) -> bool:
    """Delete a bookmark by ID."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text("DELETE FROM analyzer_bookmarks WHERE id = :id"),
            {"id": bookmark_id},
        )
        await conn.commit()
        return result.rowcount > 0
    finally:
        await conn.close()


async def delete_chapter_facts(
    novel_id: str,
    chapter_nums: list[int],
) -> int:
    """Delete chapter_facts for specified chapters. Returns number deleted."""
    if not chapter_nums:
        return 0
    conn = await get_connection()
    try:
        nums = {f"num{i}": n for i, n in enumerate(chapter_nums)}
        placeholders = ", ".join(f":{k}" for k in nums)
        result = await conn.execute(
            text(
                f"""
                DELETE FROM analyzer_chapter_facts cf
                WHERE cf.novel_id = :novel_id AND cf.chapter_id IN (
                    SELECT c.id FROM analyzer_chapters c
                    WHERE c.novel_id = cf.novel_id AND c.chapter_num IN ({placeholders})
                )
                """
            ),
            {"novel_id": novel_id, **nums},
        )
        await conn.commit()
        return result.rowcount
    finally:
        await conn.close()
