"""CRUD operations for analyzer_analysis_tasks table (ORM)."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from sqlalchemy import func, select, update, text

from shared.models.analyzer import AnalyzerAnalysisTask, AnalyzerChapter, AnalyzerNovel
from src.db.database import async_session, model_to_dict

logger = logging.getLogger(__name__)

_TASK_COLUMNS_NO_TIMING = (
    AnalyzerAnalysisTask.id,
    AnalyzerAnalysisTask.novel_id,
    AnalyzerAnalysisTask.status,
    AnalyzerAnalysisTask.chapter_start,
    AnalyzerAnalysisTask.chapter_end,
    AnalyzerAnalysisTask.current_chapter,
    AnalyzerAnalysisTask.created_at,
    AnalyzerAnalysisTask.updated_at,
)


async def create_task(
    task_id: str,
    novel_id: str,
    chapter_start: int,
    chapter_end: int,
) -> None:
    """Create a new analysis task with status=running."""
    async with async_session() as session:
        session.add(
            AnalyzerAnalysisTask(
                id=task_id,
                novel_id=novel_id,
                status="running",
                chapter_start=chapter_start,
                chapter_end=chapter_end,
                current_chapter=chapter_start,
            )
        )
        await session.commit()


async def create_task_if_idle(
    task_id: str,
    novel_id: str,
    chapter_start: int,
    chapter_end: int,
    force: bool = False,
    timing_summary: dict | None = None,
) -> dict | None:
    """Atomically create a running task, or return the existing active task.

    Locking the parent novel row serializes starts across workers without
    preventing completed task history from accumulating.
    """
    async with async_session() as session:
        await session.execute(
            select(AnalyzerNovel.id).where(AnalyzerNovel.id == novel_id).with_for_update()
        )
        # 卡死任务自动让路（2026-09-22）：服务重启会把 running 标记为 paused，
        # 而 paused 也算「活跃」——于是该书的抽取从此永远被挡住（实测书 101
        # 第 2~4 章从未抽取、记忆链冻死）。paused 说明没有事件循环在驱动它，
        # 超时（默认 5 分钟）即视为放弃，让新任务继续。
        stale = (
            await session.execute(
                select(*_TASK_COLUMNS_NO_TIMING).where(
                    AnalyzerAnalysisTask.novel_id == novel_id,
                    AnalyzerAnalysisTask.status == "paused",
                    AnalyzerAnalysisTask.updated_at < func.now() - text("interval '5 minutes'"),
                )
            )
        ).all()
        for st in stale:
            await session.execute(
                update(AnalyzerAnalysisTask)
                .where(AnalyzerAnalysisTask.id == st.id)
                .values(status="abandoned", updated_at=func.now())
            )
            logger.info("放弃卡住的 paused 任务 %s（novel=%s），让新任务继续", st.id, novel_id)

        row = (
            await session.execute(
                select(*_TASK_COLUMNS_NO_TIMING)
                .where(
                    AnalyzerAnalysisTask.novel_id == novel_id,
                    AnalyzerAnalysisTask.status.in_(("running", "paused")),
                )
                .order_by(AnalyzerAnalysisTask.created_at.desc())
                .limit(1)
            )
        ).first()
        if row:
            await session.rollback()
            return dict(row._mapping)

        targets = (timing_summary or {}).get("target_chapters")
        if targets is not None:
            if (not isinstance(targets, list) or not targets
                    or any(type(number) is not int or number <= 0 or not chapter_start <= number <= chapter_end
                           for number in targets)):
                raise ValueError("Invalid retry chapter selection")
            owned_numbers = set((await session.execute(
                select(AnalyzerChapter.chapter_num).where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num.in_(targets),
                    AnalyzerChapter.is_excluded.is_(False),
                )
            )).scalars())
            if owned_numbers != set(targets):
                raise ValueError("Retry chapters no longer belong to this selection")

        session.add(
            AnalyzerAnalysisTask(
                id=task_id,
                novel_id=novel_id,
                status="running",
                chapter_start=chapter_start,
                chapter_end=chapter_end,
                current_chapter=chapter_start,
                timing_summary=timing_summary,
            )
        )
        if force:
            # 强制重抽与任务创建同事务标记 pending。进程若在模型调用中退出，
            # resume(force=False) 不能把上一轮的 completed 误当作本轮完成。
            # 有 target_chapters 时只重置目标章：补抽 min..max 不能把中间已完成章
            # 一起打回 pending（否则记忆链会瞬间 0/N 并重复付钱）。
            where = [
                AnalyzerChapter.novel_id == novel_id,
                AnalyzerChapter.chapter_num >= chapter_start,
                AnalyzerChapter.chapter_num <= chapter_end,
            ]
            if targets is not None:
                where.append(AnalyzerChapter.chapter_num.in_(targets))
            await session.execute(
                update(AnalyzerChapter)
                .where(*where)
                .values(analysis_status="pending")
            )
        await session.commit()
        return None


async def get_task(task_id: str, *, include_timing: bool = False) -> dict | None:
    """Retrieve a task by ID."""
    async with async_session() as session:
        row = (
            await session.execute(
                select(*_TASK_COLUMNS_NO_TIMING,
                    *([AnalyzerAnalysisTask.timing_summary] if include_timing else []))
                .where(AnalyzerAnalysisTask.id == task_id)
            )
        ).first()
        return dict(row._mapping) if row else None


async def get_running_task(novel_id: str, *, include_timing: bool = False) -> dict | None:
    """Get the currently running or paused task for a novel."""
    async with async_session() as session:
        row = (
            await session.execute(
                select(*_TASK_COLUMNS_NO_TIMING,
                       *([AnalyzerAnalysisTask.timing_summary] if include_timing else []))
                .where(
                    AnalyzerAnalysisTask.novel_id == novel_id,
                    AnalyzerAnalysisTask.status.in_(("running", "paused")),
                )
                .order_by(AnalyzerAnalysisTask.created_at.desc())
                .limit(1)
            )
        ).first()
        return dict(row._mapping) if row else None


async def resume_task_if_paused(task_id: str) -> bool:
    """Claim a paused task once, using the same book lock as new starts."""
    async with async_session() as session:
        novel_id = await session.scalar(select(AnalyzerAnalysisTask.novel_id)
            .where(AnalyzerAnalysisTask.id == task_id))
        if novel_id is None:
            return False
        await session.execute(select(AnalyzerNovel.id)
            .where(AnalyzerNovel.id == novel_id).with_for_update())
        other_active = await session.scalar(select(AnalyzerAnalysisTask.id).where(
            AnalyzerAnalysisTask.novel_id == novel_id,
            AnalyzerAnalysisTask.id != task_id,
            AnalyzerAnalysisTask.status.in_(("running", "paused")),
        ).limit(1))
        if other_active is not None:
            return False
        result = await session.execute(update(AnalyzerAnalysisTask).where(
            AnalyzerAnalysisTask.id == task_id,
            AnalyzerAnalysisTask.status == "paused",
        ).values(status="running", updated_at=func.now()))
        await session.commit()
        return result.rowcount > 0


async def update_task_status(task_id: str, status: str) -> None:
    """Update task status (running/paused/cancelled/completed)."""
    async with async_session() as session:
        await session.execute(
            update(AnalyzerAnalysisTask)
            .where(AnalyzerAnalysisTask.id == task_id)
            .values(status=status, updated_at=func.now())
        )
        await session.commit()


async def finalize_task_if_running(task_id: str, status: str) -> bool:
    """Publish a terminal result only while the user still wants this task running."""
    if status not in ("completed", "completed_with_errors"):
        raise ValueError("Invalid analysis terminal status")
    async with async_session() as session:
        result = await session.execute(update(AnalyzerAnalysisTask).where(
            AnalyzerAnalysisTask.id == task_id,
            AnalyzerAnalysisTask.status == "running",
        ).values(status=status, updated_at=func.now()))
        await session.commit()
        return result.rowcount > 0


async def update_task_progress(task_id: str, current_chapter: int) -> None:
    """Update the current chapter being processed."""
    async with async_session() as session:
        await session.execute(
            update(AnalyzerAnalysisTask)
            .where(AnalyzerAnalysisTask.id == task_id)
            .values(current_chapter=current_chapter, updated_at=func.now())
        )
        await session.commit()


async def update_task_stage(
    task_id: str, stage: str, current_chapter: int | None = None,
) -> None:
    """Persist the coarse stage label alongside timing (survives page reloads)."""
    async with async_session() as session:
        task = await session.get(AnalyzerAnalysisTask, task_id)
        if task is None:
            return
        timing = dict(task.timing_summary or {})
        timing["stage"] = stage
        values: dict = {"timing_summary": timing, "updated_at": func.now()}
        if current_chapter is not None:
            values["current_chapter"] = current_chapter
        await session.execute(
            update(AnalyzerAnalysisTask)
            .where(AnalyzerAnalysisTask.id == task_id)
            .values(**values)
        )
        await session.commit()


async def update_chapter_analysis_status(
    novel_id: str,
    chapter_num: int,
    status: str,
    error_msg: str | None = None,
    error_type: str | None = None,
) -> None:
    """Update chapters.analysis_status (and optionally error info) for a chapter."""
    async with async_session() as session:
        await session.execute(
            update(AnalyzerChapter)
            .where(
                AnalyzerChapter.novel_id == novel_id,
                AnalyzerChapter.chapter_num == chapter_num,
            )
            .values(
                analysis_status=status,
                analyzed_at=func.now(),
                analysis_error=error_msg,
                error_type=error_type,
            )
        )
        await session.commit()


async def get_failed_chapters(novel_id: str) -> list[dict]:
    """Return chapters with analysis_status='failed', including error details."""
    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerChapter.chapter_num, AnalyzerChapter.title,
                       AnalyzerChapter.analysis_error, AnalyzerChapter.error_type)
                .where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.analysis_status == "failed",
                )
                .order_by(AnalyzerChapter.chapter_num)
            )
        ).all()
        return [
            {"chapter_num": r.chapter_num, "title": r.title,
             "analysis_error": r.analysis_error, "error_type": r.error_type}
            for r in rows
        ]


async def get_unfinished_chapters(novel_id: str, chapter_start: int, chapter_end: int) -> list[dict]:
    """Non-excluded leaves still pending, processing or failed in this range."""
    async with async_session() as session:
        rows = (await session.execute(select(
            AnalyzerChapter.chapter_num, AnalyzerChapter.title, AnalyzerChapter.analysis_status,
            AnalyzerChapter.analysis_error, AnalyzerChapter.error_type,
        ).where(
            AnalyzerChapter.novel_id == novel_id,
            AnalyzerChapter.chapter_num >= max(1, chapter_start),
            AnalyzerChapter.chapter_num <= chapter_end,
            AnalyzerChapter.is_excluded.is_(False),
            AnalyzerChapter.analysis_status.not_in(("completed", "done")),
        ).order_by(AnalyzerChapter.chapter_num))).all()
        return [dict(row._mapping) for row in rows]


async def get_chapter_content(novel_id: str, chapter_num: int) -> dict | None:
    """Get chapter content and metadata.

    委托给 chapter_store.get_chapter_content:正文来自主应用 Postgres,
    同时 ensure analyzer chapters 行(供 analysis_status / chapter_facts FK)。
    """
    from src.db import chapter_store  # 延迟引入避免循环

    return await chapter_store.get_chapter_content(novel_id, chapter_num)


async def save_timing_summary(task_id: str, timing: dict) -> None:
    """Persist timing_summary JSONB to analysis_tasks."""
    async with async_session() as session:
        await session.execute(
            update(AnalyzerAnalysisTask)
            .where(AnalyzerAnalysisTask.id == task_id)
            .values(timing_summary=timing, updated_at=func.now())
        )
        await session.commit()


async def append_timing_errors(task_id: str, errors: list[dict]) -> None:
    """Merge error details into timing_summary (read-modify-write, keeps timing intact).

    used by: crash handler / failed-chapter collection — completed_with_errors
    tasks must carry inspectable error details, not just the status label.
    """
    if not errors:
        return
    async with async_session() as session:
        task = (
            await session.execute(
                select(AnalyzerAnalysisTask).where(AnalyzerAnalysisTask.id == task_id)
            )
        ).scalar_one_or_none()
        if task is None:
            return
        timing = dict(task.timing_summary or {})
        merged = list(timing.get("errors") or []) + errors
        timing["errors"] = merged[-50:]  # 封顶防膨胀
        await session.execute(
            update(AnalyzerAnalysisTask)
            .where(AnalyzerAnalysisTask.id == task_id)
            .values(timing_summary=timing, updated_at=func.now())
        )
        await session.commit()


async def get_latest_task(novel_id: str) -> dict | None:
    """Get the most recent task for a novel (any status)."""
    async with async_session() as session:
        task = (
            await session.execute(
                select(AnalyzerAnalysisTask)
                .where(AnalyzerAnalysisTask.novel_id == novel_id)
                .order_by(AnalyzerAnalysisTask.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return model_to_dict(task) if task else None


async def recover_stale_tasks() -> list[str]:
    """Mark any 'running' tasks as 'paused' on server startup.

    If the server was restarted (crash, manual restart, etc.), any tasks left
    in 'running' state have no active asyncio loop driving them. Mark them
    as 'paused' first, then return their IDs so startup can resume only those
    tasks; an intentional user pause was already 'paused' and stays untouched.

    Returns the IDs of tasks interrupted by the process exit.
    """
    async with async_session() as session:
        result = await session.execute(
            update(AnalyzerAnalysisTask)
            .where(AnalyzerAnalysisTask.status == "running")
            .values(status="paused", updated_at=func.now())
            .returning(AnalyzerAnalysisTask.id)
        )
        task_ids = list(result.scalars())
        await session.commit()
        if task_ids:
            logger.info("Recovered %d stale running task(s) → paused", len(task_ids))
        return task_ids
