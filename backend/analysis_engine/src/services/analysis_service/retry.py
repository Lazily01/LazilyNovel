"""Manual failed-chapter selection; extraction uses the shared analysis pipeline."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from shared.models.analyzer import AnalyzerChapter
from src.db import analysis_task_store
from src.db.database import async_session
from src.infra.background import spawn

from .connection import manager
from .support import _is_front_back_matter


class RetryMixin:

    async def retry_failed_chapters(self, novel_id: str) -> dict:
        """Reserve one job atomically and run only this book's failed chapters."""
        # Reserve before the first await: rapid clicks cannot both pass an
        # in-process check while the database is still being queried.
        if novel_id in self._retry_progress:
            raise ValueError("已有重试任务进行中，请稍候")
        self._retry_progress[novel_id] = {"total": 0, "done": 0, "current_chapter": 0}
        task_id = None
        launched = False
        try:
            async with async_session() as session:
                rows = (await session.execute(
                    select(AnalyzerChapter.chapter_num, AnalyzerChapter.title)
                    .where(AnalyzerChapter.novel_id == novel_id,
                        AnalyzerChapter.analysis_status == "failed",
                        AnalyzerChapter.is_excluded.is_(False),
                        AnalyzerChapter.chapter_num > 0)
                    .order_by(AnalyzerChapter.chapter_num)
                )).all()
            targets = [row.chapter_num for row in rows if not _is_front_back_matter(row.title)]
            if not targets:
                return {"retried": 0, "total": 0}

            candidate_id = str(uuid.uuid4())
            existing = await analysis_task_store.create_task_if_idle(
                candidate_id, novel_id, min(targets), max(targets),
                timing_summary={"target_chapters": targets},
            )
            if existing:
                raise ValueError("已有分析或暂停任务，请先完成或取消该任务")
            task_id = candidate_id
            self._task_signals[task_id] = "running"
            self._retry_progress[novel_id] = {"task_id": task_id, "total": len(targets),
                "done": 0, "current_chapter": 0}
            await manager.broadcast(novel_id, {"type": "retry_start", "task_id": task_id,
                "total": len(targets)})
            spawn(self._run_loop(task_id, novel_id, min(targets), max(targets),
                target_chapters=targets), name=f"analysis-retry-{task_id[:8]}")
            launched = True
            return {"retried": len(targets), "total": len(targets), "task_id": task_id}
        finally:
            if not launched:
                self._retry_progress.pop(novel_id, None)
                if task_id is not None:
                    self._task_signals.pop(task_id, None)
                    await analysis_task_store.update_task_status(task_id, "completed_with_errors")
