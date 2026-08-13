"""Data access layer for chapter reading and user state."""

from src.db import main_app_bridge
from src.db.sqlite_db import get_connection


# ─── 旧路径：sqlite 直读（仅用于 legacy analyzer novel，如预烤 sample）────
# 主应用故事走 main_app_bridge 读 Postgres；novel_id 不是 int 的视为 legacy。


async def _legacy_list_chapters(novel_id: str) -> list[dict]:
    conn = await get_connection()
    try:
        cursor = await conn.execute(
            """
            SELECT id, novel_id, chapter_num, volume_num, volume_title,
                   title, content, word_count, analysis_status, analyzed_at, is_excluded
            FROM chapters
            WHERE novel_id = ?
            ORDER BY chapter_num
            """,
            (novel_id,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def _legacy_get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    conn = await get_connection()
    try:
        cursor = await conn.execute(
            """
            SELECT id, novel_id, chapter_num, volume_num, volume_title,
                   title, content, word_count, analysis_status, analyzed_at, is_excluded
            FROM chapters
            WHERE novel_id = ? AND chapter_num = ?
            """,
            (novel_id, chapter_num),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None
    finally:
        await conn.close()


async def list_chapters(novel_id: str) -> list[dict]:
    """List all chapters for a novel with analysis status and volume info.

    主应用故事：章节列表来自 Postgres，分析状态来自 sqlite（若无行=未分析）。
    legacy novel（novel_id 非 int）：sqlite 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return await _legacy_list_chapters(novel_id)

    pg_chapters = await main_app_bridge.fetch_chapters(story_id)
    if not pg_chapters:
        return []

    # 拉 sqlite 侧分析状态（chapter_num -> row）
    state_by_num: dict[int, dict] = {}
    conn = await get_connection()
    try:
        cursor = await conn.execute(
            """
            SELECT chapter_num, analysis_status, analyzed_at, is_excluded
            FROM chapters
            WHERE novel_id = ?
            """,
            (novel_id,),
        )
        for row in await cursor.fetchall():
            d = dict(row)
            state_by_num[d["chapter_num"]] = d
    finally:
        await conn.close()

    out: list[dict] = []
    for pg in pg_chapters:
        num = pg["chapter_number"]
        st = state_by_num.get(num)
        out.append(
            {
                "id": None,  # 未分析的章没有 sqlite 行；分析时 ensure
                "novel_id": novel_id,
                "chapter_num": num,
                "volume_num": pg.get("volume_number"),
                "volume_title": pg.get("volume_title"),
                "title": pg.get("title") or "",
                "content": "",  # 列表不返正文；用 get_chapter_content 取
                "word_count": len(main_app_bridge.html_to_plain(pg.get("novel_content"))),
                "analysis_status": st["analysis_status"] if st else "pending",
                "analyzed_at": st["analyzed_at"] if st else None,
                "is_excluded": st["is_excluded"] if st else 0,
            }
        )
    return out


async def _ensure_chapter_row(
    novel_id: str, story_id: int, pg: dict
) -> dict:
    """确保 sqlite chapters 行存在（供 chapter_facts 引用 + 存分析状态）。

    正文不写入 sqlite（content 留 NULL）。返回含 id 的完整行（正文取自 Postgres）。
    """
    from src.db import novel_store  # 延迟引入避免循环

    # 先确保 novels 行存在（chapters.novel_id REFERENCES novels(id)）
    await novel_store.ensure_novel_row(novel_id)

    content_plain = main_app_bridge.html_to_plain(pg.get("novel_content"))
    conn = await get_connection()
    try:
        await conn.execute(
            """
            INSERT OR IGNORE INTO chapters
                (novel_id, chapter_num, volume_num, volume_title, title, content,
                 word_count, analysis_status, is_excluded)
            VALUES (?, ?, ?, ?, ?, NULL, ?, 'pending', 0)
            """,
            (
                novel_id,
                pg["chapter_number"],
                pg.get("volume_number"),
                pg.get("volume_title"),
                pg.get("title") or "",
                len(content_plain),
            ),
        )
        await conn.commit()
        cursor = await conn.execute(
            """
            SELECT id, novel_id, chapter_num, volume_num, volume_title, title,
                   word_count, analysis_status, analyzed_at, is_excluded
            FROM chapters
            WHERE novel_id = ? AND chapter_num = ?
            """,
            (novel_id, pg["chapter_number"]),
        )
        row = await cursor.fetchone()
    finally:
        await conn.close()

    d = dict(row) if row else {}
    d["content"] = content_plain  # 正文来自 Postgres（live）
    return d


async def get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    """Get a single chapter's full content + analysis state.

    主应用故事：正文来自 Postgres（现剥纯文本），分析状态来自 sqlite。
    legacy novel：sqlite 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return await _legacy_get_chapter_content(novel_id, chapter_num)

    pg = await main_app_bridge.fetch_chapter(story_id, chapter_num)
    if not pg:
        return None

    # 确保 sqlite 行存在（chapter_facts FK + 状态），再返回带 id 的行
    return await _ensure_chapter_row(novel_id, story_id, pg)


async def get_chapter_entities(novel_id: str, chapter_num: int) -> list[dict]:
    """Get entity names from a chapter's ChapterFact for highlighting."""
    conn = await get_connection()
    try:
        cursor = await conn.execute(
            """
            SELECT cf.fact_json
            FROM chapter_facts cf
            JOIN chapters c ON cf.chapter_id = c.id AND cf.novel_id = c.novel_id
            WHERE c.novel_id = ? AND c.chapter_num = ?
            """,
            (novel_id, chapter_num),
        )
        row = await cursor.fetchone()
        if not row:
            return []

        import json

        fact = json.loads(row["fact_json"])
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
            if loc and "/" not in loc and "→" not in loc and "（" not in loc:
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
        cursor = await conn.execute(
            """
            SELECT novel_id, last_chapter, scroll_position, chapter_range, updated_at
            FROM user_state
            WHERE novel_id = ?
            """,
            (novel_id,),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None
    finally:
        await conn.close()


async def search_chapters(
    novel_id: str, query: str, limit: int = 50
) -> list[dict]:
    """Full-text search across all chapters of a novel.

    主应用故事：在 Postgres 章节正文（现剥纯文本）里搜。
    legacy novel：sqlite LIKE。
    """
    if not query:
        return []
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        # legacy 路径
        conn = await get_connection()
        try:
            pattern = f"%{query}%"
            cursor = await conn.execute(
                """
                SELECT chapter_num, title, content
                FROM chapters
                WHERE novel_id = ? AND content LIKE ?
                ORDER BY chapter_num
                LIMIT ?
                """,
                (novel_id, pattern, limit),
            )
            rows = await cursor.fetchall()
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
        content: str = row["content"]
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
            {"chapter_num": row["chapter_num"], "title": row["title"], "snippet": snippet}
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
            """
            INSERT INTO user_state (novel_id, last_chapter, scroll_position, chapter_range, updated_at)
            VALUES (?, ?, ?, ?, datetime('now'))
            ON CONFLICT(novel_id) DO UPDATE SET
                last_chapter = excluded.last_chapter,
                scroll_position = excluded.scroll_position,
                chapter_range = excluded.chapter_range,
                updated_at = datetime('now')
            """,
            (novel_id, last_chapter, scroll_position, chapter_range),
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
        placeholders = ",".join("?" for _ in chapter_nums)
        if excluded:
            await conn.execute(
                f"""
                UPDATE chapters SET is_excluded = 1
                WHERE novel_id = ? AND chapter_num IN ({placeholders})
                """,
                [novel_id, *chapter_nums],
            )
        else:
            await conn.execute(
                f"""
                UPDATE chapters SET is_excluded = 0, analysis_status = 'pending', analyzed_at = NULL
                WHERE novel_id = ? AND chapter_num IN ({placeholders})
                """,
                [novel_id, *chapter_nums],
            )
        await conn.commit()
    finally:
        await conn.close()


async def get_bookmarks(novel_id: str) -> list[dict]:
    """List all bookmarks for a novel."""
    conn = await get_connection()
    try:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bookmarks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT NOT NULL,
                chapter_num INTEGER NOT NULL,
                scroll_position REAL DEFAULT 0,
                note TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(novel_id, chapter_num, scroll_position)
            )
            """
        )
        cursor = await conn.execute(
            """
            SELECT id, novel_id, chapter_num, scroll_position, note, created_at
            FROM bookmarks
            WHERE novel_id = ?
            ORDER BY created_at DESC
            """,
            (novel_id,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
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
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bookmarks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT NOT NULL,
                chapter_num INTEGER NOT NULL,
                scroll_position REAL DEFAULT 0,
                note TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(novel_id, chapter_num, scroll_position)
            )
            """
        )
        cursor = await conn.execute(
            """
            INSERT INTO bookmarks (novel_id, chapter_num, scroll_position, note)
            VALUES (?, ?, ?, ?)
            """,
            (novel_id, chapter_num, round(scroll_position, 4), note),
        )
        await conn.commit()
        bookmark_id = cursor.lastrowid
        cursor2 = await conn.execute(
            "SELECT id, novel_id, chapter_num, scroll_position, note, created_at FROM bookmarks WHERE id = ?",
            (bookmark_id,),
        )
        row = await cursor2.fetchone()
        return dict(row) if row else {}
    finally:
        await conn.close()


async def delete_bookmark(bookmark_id: int) -> bool:
    """Delete a bookmark by ID."""
    conn = await get_connection()
    try:
        cursor = await conn.execute(
            "DELETE FROM bookmarks WHERE id = ?",
            (bookmark_id,),
        )
        await conn.commit()
        return cursor.rowcount > 0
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
        placeholders = ",".join("?" for _ in chapter_nums)
        cursor = await conn.execute(
            f"""
            DELETE FROM chapter_facts
            WHERE novel_id = ? AND chapter_id IN (
                SELECT id FROM chapters
                WHERE novel_id = ? AND chapter_num IN ({placeholders})
            )
            """,
            [novel_id, novel_id, *chapter_nums],
        )
        await conn.commit()
        return cursor.rowcount
    finally:
        await conn.close()
