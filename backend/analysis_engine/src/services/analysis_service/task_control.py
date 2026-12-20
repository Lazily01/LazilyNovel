"""Task lifecycle control (start/resume/pause/cancel) and progress helpers."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging
import time
import uuid

from src.db import analysis_task_store, entity_dictionary_store
from src.infra.background import spawn

from .connection import manager
from .support import _active_endpoint

logger = logging.getLogger(__name__)


class TaskControlMixin:

    def get_live_timing(self, novel_id: str) -> dict | None:
        """Return live timing stats for a running analysis, or None."""
        return self._live_timing.get(novel_id)

    def get_retry_progress(self, novel_id: str) -> dict | None:
        """Return retry progress for a novel, or None."""
        return self._retry_progress.get(novel_id)

    def get_retrying_novel_ids(self) -> list[str]:
        """Return novel IDs with active retries."""
        return list(self._retry_progress.keys())

    @staticmethod

    async def _broadcast_stage(novel_id: str, chapter: int, label: str) -> None:
        """Broadcast a stage label for the current chapter processing step."""
        ep = _active_endpoint()
        await manager.broadcast(novel_id, {
            "type": "stage",
            "chapter": chapter,
            "stage_label": label,
            "llm_model": ep["model"] if ep else None,
            "llm_provider": (ep or {}).get("protocol", "openai") if ep else "none",
        })

    async def start(
        self,
        novel_id: str,
        chapter_start: int,
        chapter_end: int,
        force: bool = False,
        *, target_chapters: list[int] | None = None,
        deep_review: bool | None = None,
    ) -> str:
        """Start analysis, returns task_id. The analysis loop runs as a background task.

        If force=True, re-analyze even already-completed chapters.
        If force=False (default), skip chapters with analysis_status='completed'.
        If deep_review is given, it decides for every chapter whether to run the
        full grounding review (None keeps the per-chapter policy).
        """
        task_id = str(uuid.uuid4())
        if target_chapters is not None and (not target_chapters
                or any(type(number) is not int or not chapter_start <= number <= chapter_end for number in target_chapters)):
            raise ValueError("升级章节选择无效")
        selection = sorted(set(target_chapters)) if target_chapters is not None else None
        summary: dict = {}
        if selection is not None:
            summary.update({"target_chapters": selection, "memory_upgrade": True})
        if deep_review is not None:
            summary["deep_review"] = deep_review
        existing = await analysis_task_store.create_task_if_idle(
            task_id, novel_id, chapter_start, chapter_end, force=force,
            **({"timing_summary": summary} if summary else {}),
        )
        if existing:
            raise ValueError(f"Novel {novel_id} already has an active task: {existing['id']}")
        self._task_signals[task_id] = "running"

        # Take the same persistent book mutex as manual retry before any paid
        # pre-scan. A rejected concurrent start must not make model calls.
        if not force:
            try:
                await self._ensure_prescan(novel_id)
            except BaseException as error:
                self._task_signals.pop(task_id, None)
                status = "cancelled" if isinstance(error, asyncio.CancelledError) else "completed_with_errors"
                await analysis_task_store.update_task_status(task_id, status)
                raise

        # Launch background analysis loop
        spawn(self._run_loop(task_id, novel_id, chapter_start, chapter_end, force,
              **({"target_chapters": selection} if selection is not None else {}),
              deep_review_mode=deep_review),
              name=f"analysis-loop-{task_id[:8]}")

        return task_id

    async def resume(self, task_id: str) -> None:
        """Resume a paused task."""
        task = await analysis_task_store.get_task(task_id, include_timing=True)
        if not task:
            raise ValueError(f"Task {task_id} not found")
        if task["status"] != "paused":
            raise ValueError(f"Task {task_id} is not paused (status={task['status']})")

        stored = task.get("timing_summary") or {}
        selection = stored.get("target_chapters")
        # 分层抽取模式必须随任务一起恢复：否则暂停后恢复会退回默认逐章策略，
        # 让「全量复核」任务在中途悄悄降级。
        deep_review = stored.get("deep_review")
        if not isinstance(deep_review, bool):
            deep_review = None
        targets = None
        if selection is not None:
            if (not isinstance(selection, list) or not selection
                    or any(type(number) is not int or number <= 0 or not task["chapter_start"] <= number <= task["chapter_end"]
                           for number in selection)):
                raise ValueError("Invalid stored retry chapter selection")
            targets = sorted(set(selection))

        if not await analysis_task_store.resume_task_if_paused(task_id):
            raise ValueError("该任务已恢复，或本书已有其他活动任务")
        self._task_signals[task_id] = "running"

        novel_id = task["novel_id"]
        await manager.broadcast(novel_id, {"type": "task_status", "status": "running"})

        # Only start a new loop if the old one has fully exited.
        # If the old loop is still running (finishing its current chapter after
        # pause was signalled), it will see the signal reset to "running" and
        # continue on its own — no new loop needed.
        if task_id not in self._active_loops:
            # current_chapter 初始为 chapter_start（首章尚未完成时即为此值）。
            # 不 +1，依赖主循环「跳过已完成章节」逻辑：首章未完成则重做，已完成则跳过。
            resume_from = task["current_chapter"]
            chapter_end = task["chapter_end"]
            if targets is not None:
                # Completed targets are skipped by source/version, so replaying
                # the original sparse list preserves earlier failures and never
                # expands into the non-target chapters between them.
                resume_from = min(targets)
                self._retry_progress[novel_id] = {"task_id": task_id, "total": len(targets),
                    "done": 0, "current_chapter": 0}
            spawn(self._run_loop(
                task_id, novel_id, resume_from, chapter_end,
                task_chapter_start=task["chapter_start"],
                target_chapters=targets,
                deep_review_mode=deep_review,
            ),
                  name=f"analysis-resume-{task_id[:8]}")

    async def pause(self, task_id: str) -> None:
        """Signal a running task to pause after current chapter.

        Updates DB and broadcasts immediately so the UI responds instantly.
        The loop will finish the current chapter and then stop.
        """
        task = await analysis_task_store.get_task(task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")
        if task["status"] != "running":
            raise ValueError(f"Task {task_id} is {task['status']}, cannot pause")
        self._task_signals[task_id] = "paused"
        # Immediate DB + broadcast so frontend updates without waiting for the loop
        await analysis_task_store.update_task_status(task_id, "paused")
        await manager.broadcast(task["novel_id"], {"type": "task_status", "status": "paused"})

    async def cancel(self, task_id: str) -> None:
        """Signal a running task to cancel after current chapter.

        Updates DB and broadcasts immediately so the UI responds instantly.
        """
        task = await analysis_task_store.get_task(task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")
        if task["status"] != "running":
            raise ValueError(f"Task {task_id} is {task['status']}, cannot cancel")
        self._task_signals[task_id] = "cancelled"
        # Immediate DB + broadcast so frontend updates without waiting for the loop
        await analysis_task_store.update_task_status(task_id, "cancelled")
        await manager.broadcast(task["novel_id"], {"type": "task_status", "status": "cancelled"})

    async def _ensure_prescan(self, novel_id: str) -> None:
        """Ensure pre-scan is done before analysis starts.

        - pending: trigger synchronously
        - running: wait up to 120s
        - failed: log warning, continue without dictionary
        - completed: no-op
        """
        status = await entity_dictionary_store.get_prescan_status(novel_id)

        if status == "completed":
            return

        if status == "pending":
            try:
                from src.extraction.entity_pre_scanner import EntityPreScanner
                scanner = EntityPreScanner()
                await scanner.scan(novel_id)
            except Exception:
                logger.warning("分析启动前预扫描失败，将以无词典模式继续", exc_info=True)
            return

        if status == "running":
            # Poll every 5s, up to 120s
            for _ in range(24):
                await asyncio.sleep(5)
                status = await entity_dictionary_store.get_prescan_status(novel_id)
                if status != "running":
                    break
            if status == "running":
                logger.warning("预扫描超时(120s)，将以无词典模式继续")
            return

        # status == "failed"
        logger.warning("预扫描状态为 failed，将以无词典模式继续")

    def _update_live_timing(
        self, novel_id: str, chapter_times: list[int],
        analysis_start_ms: int, total: int, done_count: int,
    ) -> None:
        """Update in-memory live timing dict for REST polling."""
        avg_ms = sum(chapter_times) // len(chapter_times)
        remaining = total - done_count
        self._live_timing[novel_id] = {
            "last_chapter_ms": chapter_times[-1],
            "avg_chapter_ms": avg_ms,
            "elapsed_total_ms": int(time.time() * 1000) - analysis_start_ms,
            "eta_ms": avg_ms * remaining,
        }
