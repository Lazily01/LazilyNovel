"""Data access layer for novels and chapters."""

from src.db import main_app_bridge
from src.db.sqlite_db import get_connection
from src.utils.chapter_splitter import ChapterInfo


async def ensure_novel_row(novel_id: str) -> bool:
    """确保 analyzer novels 行存在（供 chapters FK）。

    主应用故事：从 Postgres Story 读 title/total_chapters，INSERT OR IGNORE。
    legacy novel（非 int id）或主应用无此 story：返回 False（不创建）。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return False  # legacy novel，由导入流程负责建行
    story = await main_app_bridge.fetch_story(story_id)
    if not story:
        return False
    conn = await get_connection()
    try:
        await conn.execute(
            """
            INSERT OR IGNORE INTO novels (id, title, author, file_hash, total_chapters, total_words)
            VALUES (?, ?, NULL, NULL, ?, 0)
            """,
            (novel_id, story["title"], story.get("total_chapters") or 0),
        )
        await conn.commit()
    finally:
        await conn.close()
    return True


async def insert_novel(
    novel_id: str,
    title: str,
    author: str | None,
    file_hash: str,
    total_chapters: int,
    total_words: int,
    conn=None,
) -> None:
    own_conn = conn is None
    if own_conn:
        conn = await get_connection()
    try:
        await conn.execute(
            """
            INSERT INTO novels (id, title, author, file_hash, total_chapters, total_words)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (novel_id, title, author, file_hash, total_chapters, total_words),
        )
        if own_conn:
            await conn.commit()
    finally:
        if own_conn:
            await conn.close()


async def insert_chapters(
    novel_id: str,
    chapters: list[ChapterInfo],
    excluded_nums: set[int] | None = None,
    conn=None,
) -> None:
    own_conn = conn is None
    if own_conn:
        conn = await get_connection()
    try:
        await conn.executemany(
            """
            INSERT INTO chapters (novel_id, chapter_num, volume_num, volume_title, title, content, word_count, is_excluded)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    novel_id,
                    ch.chapter_num,
                    ch.volume_num,
                    ch.volume_title,
                    ch.title,
                    ch.content,
                    ch.word_count,
                    1 if excluded_nums and ch.chapter_num in excluded_nums else 0,
                )
                for ch in chapters
            ],
        )
        if own_conn:
            await conn.commit()
    finally:
        if own_conn:
            await conn.close()


async def list_novels() -> list[dict]:
    """书架：列出主应用故事，合并 analyzer 的分析进度/失败数/最近打开。

    主应用故事来自 Postgres；analyzer 的 sqlite 只贡献分析状态。
    legacy analyzer novel（如预烤 sample）不在此列--书架只展示作者自己的故事。
    """
    stories = await main_app_bridge.fetch_all_stories()
    if not stories:
        return []

    # 一次性按 novel_id 聚合 sqlite 侧状态
    conn = await get_connection()
    try:
        cur = await conn.execute(
            """
            SELECT novel_id,
                   SUM(CASE WHEN analysis_status = 'completed' THEN 1 ELSE 0 END) AS completed,
                   SUM(CASE WHEN analysis_status = 'failed' THEN 1 ELSE 0 END) AS failed
            FROM chapters
            GROUP BY novel_id
            """
        )
        status_map = {r["novel_id"]: dict(r) for r in await cur.fetchall()}
        cur2 = await conn.execute(
            "SELECT novel_id, last_chapter, updated_at FROM user_state"
        )
        us_map = {r["novel_id"]: dict(r) for r in await cur2.fetchall()}
    finally:
        await conn.close()

    out: list[dict] = []
    for s in stories:
        novel_id = str(s["id"])
        st = status_map.get(novel_id, {})
        us = us_map.get(novel_id, {})
        total = s.get("total_chapters") or 0
        completed = st.get("completed") or 0
        created = s.get("created_at")
        updated = s.get("updated_at")
        out.append(
            {
                "id": novel_id,
                "title": s["title"],
                "author": None,
                "total_chapters": total,
                "total_words": 0,
                "created_at": created.isoformat() if created else None,
                "updated_at": updated.isoformat() if updated else None,
                "is_sample": 0,
                "analysis_progress": (completed / total) if total else 0,
                "failed_count": st.get("failed") or 0,
                "reading_progress": 0,
                "last_opened": us.get("updated_at"),
            }
        )
    return out


async def get_novel(novel_id: str) -> dict | None:
    """取小说元数据。

    主应用故事：从 Postgres Story 读 title/total_chapters/genre/era/…，
    合并 sqlite novels 行的 analyzer 状态（is_sample/synopsis/prescan_status）。
    legacy novel：sqlite 直读。
    """
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        conn = await get_connection()
        try:
            cursor = await conn.execute(
                "SELECT id, title, author, file_hash, total_chapters, total_words, is_sample, synopsis, created_at, updated_at FROM novels WHERE id = ?",
                (novel_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None
        finally:
            await conn.close()

    story = await main_app_bridge.fetch_story(story_id)
    if not story:
        return None

    # 确保 analyzer novels 行存在（analysis_progress 等查询依赖它），再读状态
    await ensure_novel_row(novel_id)
    conn = await get_connection()
    try:
        cursor = await conn.execute(
            "SELECT is_sample, synopsis, prescan_status, created_at, updated_at FROM novels WHERE id = ?",
            (novel_id,),
        )
        row = await cursor.fetchone()
        # 章节分析状态：completed/failed 计数（sqlite chapters 行由 ensure_chapter_row 创建）
        cursor2 = await conn.execute(
            """
            SELECT
              SUM(CASE WHEN analysis_status = 'completed' THEN 1 ELSE 0 END) AS completed,
              SUM(CASE WHEN analysis_status = 'failed' THEN 1 ELSE 0 END) AS failed
            FROM chapters WHERE novel_id = ?
            """,
            (novel_id,),
        )
        st2 = await cursor2.fetchone()
    finally:
        await conn.close()
    st = dict(row) if row else {}
    ch_st = dict(st2) if st2 else {}
    completed = ch_st.get("completed") or 0
    failed = ch_st.get("failed") or 0
    total = story.get("total_chapters") or 0

    return {
        "id": novel_id,
        "title": story["title"],
        "author": None,  # 主应用 Story 无 author 字段
        "file_hash": None,
        "total_chapters": total,
        "total_words": 0,  # 按需现算，不缓存
        "is_sample": st.get("is_sample") or 0,
        "synopsis": st.get("synopsis"),
        "prescan_status": st.get("prescan_status") or "pending",
        "created_at": st.get("created_at"),
        "updated_at": st.get("updated_at"),
        "analysis_progress": (completed / total) if total else 0,
        "failed_count": failed,
        # 主应用元数据，供提取题材分支等使用
        "genre": story.get("genre") or "",
        "era": story.get("era") or "",
        "perspective": story.get("perspective") or "",
        "character_profiles": story.get("character_profiles") or "",
    }


async def delete_novel(novel_id: str) -> bool:
    """Delete a novel and all associated data. Returns True if a row was deleted."""
    conn = await get_connection()
    try:
        cursor = await conn.execute("DELETE FROM novels WHERE id = ?", (novel_id,))
        await conn.commit()
        return cursor.rowcount > 0
    finally:
        await conn.close()


async def find_by_hash(file_hash: str) -> dict | None:
    conn = await get_connection()
    try:
        cursor = await conn.execute(
            "SELECT id, title, author, total_chapters, total_words, created_at, updated_at FROM novels WHERE file_hash = ?",
            (file_hash,),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None
    finally:
        await conn.close()
