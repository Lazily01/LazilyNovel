"""Manual retry of failed chapters."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging

from sqlalchemy import select

from shared.models.analyzer import AnalyzerChapter
from src.db import analysis_task_store, chapter_fact_store, world_structure_store
from src.db.database import async_session
from src.extraction.fact_validator import FactValidator

from .connection import manager
from .support import _chapter_content_matches, _classify_error, _current_model_name

logger = logging.getLogger(__name__)


class RetryMixin:

    async def retry_failed_chapters(self, novel_id: str) -> dict:
        """Start retrying failed chapters in the background. Returns immediately."""
        # 并发防护：已有重试任务进行中则拒绝，避免双重 LLM 调用/双写
        if novel_id in self._retry_progress:
            raise ValueError("已有重试任务进行中，请稍候")

        # Get failed chapters
        async with async_session() as session:
            result = await session.execute(
                select(
                    AnalyzerChapter.id, AnalyzerChapter.chapter_num, AnalyzerChapter.content
                )
                .where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.analysis_status == "failed",
                )
                .order_by(AnalyzerChapter.chapter_num)
            )
            rows = [dict(r._mapping) for r in result.fetchall()]

        if not rows:
            return {"retried": 0, "total": 0}

        # Launch retry in background（外层 finally 兜底清理 _retry_progress，避免异常后永久残留）
        asyncio.create_task(self._retry_failed_safe(novel_id, rows))
        return {"retried": len(rows), "total": len(rows)}

    async def _retry_failed_safe(self, novel_id: str, rows: list[dict]) -> None:
        try:
            await self._retry_failed_bg(novel_id, rows)
        finally:
            self._retry_progress.pop(novel_id, None)

    async def _retry_failed_bg(self, novel_id: str, rows: list[dict]) -> None:
        """Background coroutine: retry failed chapters with WS progress."""
        ws_struct = await world_structure_store.load(novel_id)
        loc_parents = ws_struct.location_parents if ws_struct else None
        loc_tiers = dict(ws_struct.location_tiers) if ws_struct and ws_struct.location_tiers else None
        # Per-retry validator to avoid shared state
        _retry_validator = FactValidator(
            genre=ws_struct.novel_genre_hint if ws_struct and ws_struct.novel_genre_hint else None
        )
        total = len(rows)
        succeeded = 0
        failed_count = 0

        self._retry_progress[novel_id] = {"total": total, "done": 0, "current_chapter": 0}

        await manager.broadcast(novel_id, {
            "type": "retry_start",
            "total": total,
        })

        for i, row in enumerate(rows):
            ch_id = row["id"]
            ch_num = row["chapter_num"]
            # 正文从 get_chapter_content 取：主应用小说的 analyzer_chapters.content 恒为 NULL，
            # 正文只存主应用 Postgres，直接读 row["content"] 会拿到 None 导致每次重试必然失败。
            chapter = await analysis_task_store.get_chapter_content(novel_id, ch_num)
            if not chapter or not chapter.get("content"):
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": ch_num,
                    "status": "failed",
                    "error": "章节正文为空，无法重试",
                    "error_type": "empty_content",
                })
                failed_count += 1
                continue
            ch_content = chapter["content"]

            self._retry_progress[novel_id] = {"total": total, "done": i, "current_chapter": ch_num}
            await manager.broadcast(novel_id, {
                "type": "retry_progress",
                "chapter": ch_num,
                "done": i,
                "total": total,
            })

            try:
                ctx = await self.context_builder.build(
                    novel_id, ch_num,
                    location_parents=loc_parents,
                    location_tiers=loc_tiers,
                )
                fact, usage, _meta = await self.extractor.extract(
                    novel_id=novel_id,
                    chapter_id=ch_num,
                    chapter_text=ch_content,
                    context_summary=ctx,
                )
                if not await _chapter_content_matches(novel_id, ch_num, ch_content):
                    logger.info("跳过过期手动重试 novel=%s ch=%s", novel_id, ch_num)
                    await analysis_task_store.update_chapter_analysis_status(
                        novel_id, ch_num, "pending"
                    )
                    await manager.broadcast(novel_id, {
                        "type": "chapter_done", "chapter": ch_num, "status": "pending",
                    })
                    failed_count += 1
                    continue
                fact = _retry_validator.validate(fact)

                saved = await chapter_fact_store.insert_chapter_fact(
                    novel_id=novel_id,
                    chapter_id=ch_id,
                    fact=fact,
                    llm_model=_current_model_name(),
                    extraction_ms=0,
                    input_tokens=usage.prompt_tokens,
                    output_tokens=usage.completion_tokens,
                    cost_usd=0.0,
                    cost_cny=0.0,
                    expected_content=ch_content,
                )
                if not saved:
                    logger.info("手动重试落库时正文已变 novel=%s ch=%s", novel_id, ch_num)
                    await analysis_task_store.update_chapter_analysis_status(
                        novel_id, ch_num, "pending"
                    )
                    await manager.broadcast(novel_id, {
                        "type": "chapter_done", "chapter": ch_num, "status": "pending",
                    })
                    failed_count += 1
                    continue
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, ch_num, "completed"
                )
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": ch_num,
                    "status": "retry_success",
                })
                succeeded += 1
            except Exception as e:
                err_type, err_msg = _classify_error(e)
                logger.warning("Manual retry failed for chapter %d [%s]: %s", ch_num, err_type, e)
                await analysis_task_store.update_chapter_analysis_status(
                    novel_id, ch_num, "failed",
                    error_msg=err_msg, error_type=err_type,
                )
                await manager.broadcast(novel_id, {
                    "type": "chapter_done",
                    "chapter": ch_num,
                    "status": "failed",
                    "error": err_msg,
                    "error_type": err_type,
                })
                failed_count += 1

        # Update task status: if all failures resolved → completed
        latest_task = await analysis_task_store.get_latest_task(novel_id)
        if latest_task and latest_task["status"] == "completed_with_errors":
            still_failed = await analysis_task_store.get_failed_chapters(novel_id)
            if not still_failed:
                await analysis_task_store.update_task_status(
                    latest_task["id"], "completed"
                )

        self._retry_progress.pop(novel_id, None)

        # 重试完成后失效缓存，让聚合/百科读到重试后的最新事实
        try:
            from src.services.alias_resolver import invalidate_alias_cache
            from src.services import entity_aggregator
            from src.services.org_alias_resolver import invalidate_org_alias_cache
            from src.services.foreshadowing_service import invalidate_fs_cache
            invalidate_alias_cache(novel_id)
            invalidate_org_alias_cache(novel_id)
            invalidate_fs_cache(novel_id)
            entity_aggregator.invalidate_cache(novel_id)
        except Exception:
            logger.warning("重试后缓存失效失败 for novel %s", novel_id, exc_info=True)

        await manager.broadcast(novel_id, {
            "type": "retry_done",
            "total": total,
            "succeeded": succeeded,
            "failed": failed_count,
        })
