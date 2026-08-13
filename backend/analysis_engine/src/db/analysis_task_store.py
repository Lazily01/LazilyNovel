"""CRUD operations for analyzer_analysis_tasks table."""

import logging

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind, row_to_dict, row_to_dict

logger = logging.getLogger(__name__)


async def create_task(
    task_id: str,
    novel_id: str,
    chapter_start: int,
    chapter_end: int,
) -> None:
    """Create a new analysis task with status=running."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """
                INSERT INTO analyzer_analysis_tasks
                    (id, novel_id, status, chapter_start, chapter_end, current_chapter)
                VALUES (:id, :novel_id, 'running', :chapter_start, :chapter_end, :current_chapter)
                """
            ),
            {
                "id": task_id,
                "novel_id": novel_id,
                "chapter_start": chapter_start,
                "chapter_end": chapter_end,
                "current_chapter": chapter_start,
            },
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_task(task_id: str) -> dict | None:
    """Retrieve a task by ID."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, novel_id, status, chapter_start, chapter_end,
                       current_chapter, created_at, updated_at
                FROM analyzer_analysis_tasks WHERE id = :id
                """
            ),
            {"id": task_id},
        )
        return row_to_dict(result.fetchone())
    finally:
        await conn.close()


async def get_running_task(novel_id: str) -> dict | None:
    """Get the currently running or paused task for a novel."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, novel_id, status, chapter_start, chapter_end,
                       current_chapter, created_at, updated_at
                FROM analyzer_analysis_tasks
                WHERE novel_id = :novel_id AND status IN ('running', 'paused')
                ORDER BY created_at DESC LIMIT 1
                """
            ),
            {"novel_id": novel_id},
        )
        return row_to_dict(result.fetchone())
    finally:
        await conn.close()


async def update_task_status(task_id: str, status: str) -> None:
    """Update task status (running/paused/cancelled/completed)."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                "UPDATE analyzer_analysis_tasks SET status = :status, "
                "updated_at = NOW() WHERE id = :id"
            ),
            {"status": status, "id": task_id},
        )
        await conn.commit()
    finally:
        await conn.close()


async def update_task_progress(task_id: str, current_chapter: int) -> None:
    """Update the current chapter being processed."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                "UPDATE analyzer_analysis_tasks SET current_chapter = :current_chapter, "
                "updated_at = NOW() WHERE id = :id"
            ),
            {"current_chapter": current_chapter, "id": task_id},
        )
        await conn.commit()
    finally:
        await conn.close()


async def update_chapter_analysis_status(
    novel_id: str,
    chapter_num: int,
    status: str,
    error_msg: str | None = None,
    error_type: str | None = None,
) -> None:
    """Update chapters.analysis_status (and optionally error info) for a chapter."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """
                UPDATE analyzer_chapters
                SET analysis_status = :status, analyzed_at = NOW(),
                    analysis_error = :error_msg, error_type = :error_type
                WHERE novel_id = :novel_id AND chapter_num = :chapter_num
                """
            ),
            {
                "status": status,
                "error_msg": error_msg,
                "error_type": error_type,
                "novel_id": novel_id,
                "chapter_num": chapter_num,
            },
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_failed_chapters(novel_id: str) -> list[dict]:
    """Return chapters with analysis_status='failed', including error details."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT chapter_num, title, analysis_error, error_type
                FROM analyzer_chapters
                WHERE novel_id = :novel_id AND analysis_status = 'failed'
                ORDER BY chapter_num
                """
            ),
            {"novel_id": novel_id},
        )
        return [dict(row._mapping) for row in result.fetchall()]
    finally:
        await conn.close()


async def get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    """Get chapter content and metadata.

    委托给 chapter_store.get_chapter_content:正文来自主应用 Postgres,
    同时 ensure analyzer chapters 行(供 analysis_status / chapter_facts FK)。
    """
    from src.db import chapter_store  # 延迟引入避免循环

    return await chapter_store.get_chapter_content(novel_id, chapter_num)


async def save_timing_summary(task_id: str, timing: dict) -> None:
    """Persist timing_summary JSONB to analysis_tasks."""
    conn = await get_connection()
    try:
        await conn.execute(
            jsonb_bind(
                "UPDATE analyzer_analysis_tasks SET timing_summary = :timing_summary, "
                "updated_at = NOW() WHERE id = :id",
                "timing_summary",
            ),
            {"timing_summary": timing, "id": task_id},
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_latest_task(novel_id: str) -> dict | None:
    """Get the most recent task for a novel (any status)."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, novel_id, status, chapter_start, chapter_end,
                       current_chapter, timing_summary, created_at, updated_at
                FROM analyzer_analysis_tasks
                WHERE novel_id = :novel_id
                ORDER BY created_at DESC LIMIT 1
                """
            ),
            {"novel_id": novel_id},
        )
        row = result.fetchone()
        if not row:
            return None
        # timing_summary 已是 JSONB 对象,无需再解析
        return row_to_dict(row)
    finally:
        await conn.close()


async def recover_stale_tasks() -> int:
    """Mark any 'running' tasks as 'paused' on server startup.

    If the server was restarted (crash, manual restart, etc.), any tasks left
    in 'running' state have no active asyncio loop driving them. Mark them
    as 'paused' so the user can resume from where they left off.

    Returns the number of tasks recovered.
    """
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                UPDATE analyzer_analysis_tasks
                SET status = 'paused', updated_at = NOW()
                WHERE status = 'running'
                """
            )
        )
        await conn.commit()
        count = result.rowcount
        if count > 0:
            logger.info("Recovered %d stale running task(s) → paused", count)
        return count
    finally:
        await conn.close()
