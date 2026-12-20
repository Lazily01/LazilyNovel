from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
from sqlalchemy import select
from shared.models.analyzer import AnalyzerChapter
from src.db import entity_dictionary_store
from src.db.database import async_session
from src.models.entity_dict import EntityDictEntry
import logging
logger = logging.getLogger("src.extraction/entity_pre_scanner")

from .llm import LlmMixin
from .merge import MergeMixin
from .phase1 import Phase1Mixin


class EntityPreScanner(Phase1Mixin, LlmMixin, MergeMixin):
    """Scans full novel text to build an entity dictionary."""

    async def scan(self, novel_id: str) -> list[EntityDictEntry]:
        """Main entry: run Phase 1 statistical scan, save results to DB.

        Phase 2 (LLM classification) is called after Phase 1 if available.
        """
        logger.info("预扫描开始: novel_id=%s", novel_id)
        await entity_dictionary_store.update_prescan_status(novel_id, "running")

        try:
            # Load all chapter texts and titles
            chapters, titles = await self._load_chapters(novel_id)
            if not chapters:
                logger.warning("预扫描跳过: 无章节数据 novel_id=%s", novel_id)
                await entity_dictionary_store.update_prescan_status(novel_id, "completed")
                return []

            full_text = "\n".join(chapters)

            # Phase 1: Statistical scan (CPU-bound, run in thread)
            candidates = await asyncio.to_thread(
                self._phase1_scan, chapters, titles, full_text
            )

            logger.info(
                "Phase 1 完成: %d 个候选实体, novel_id=%s",
                len(candidates), novel_id,
            )

            # Phase 2: LLM classification (implemented in Story 8.3)
            self._detected_genre_hint = ""
            try:
                candidates = await self._classify_with_llm(candidates)
                logger.info(
                    "Phase 2 完成: %d 个实体, novel_id=%s",
                    len(candidates), novel_id,
                )
            except Exception:
                logger.warning(
                    "Phase 2 LLM 分类失败，使用 Phase 1 统计结果",
                    exc_info=True,
                )

            # Persist detected genre_hint to WorldStructure when unset (helps EPUB imports)
            if getattr(self, "_detected_genre_hint", ""):
                try:
                    from src.db import world_structure_store
                    from src.models.world_structure import WorldStructure
                    ws = await world_structure_store.load(novel_id)
                    if ws is None:
                        await world_structure_store.save(
                            novel_id,
                            WorldStructure(novel_id=novel_id, novel_genre_hint=self._detected_genre_hint),
                        )
                    elif not ws.novel_genre_hint:
                        ws.novel_genre_hint = self._detected_genre_hint
                        await world_structure_store.save(novel_id, ws)
                except Exception:
                    logger.debug("保存预扫描题材提示失败 novel_id=%s", novel_id, exc_info=True)

            # Save to DB
            await entity_dictionary_store.delete_all(novel_id)
            await entity_dictionary_store.insert_batch(novel_id, candidates)
            await entity_dictionary_store.update_prescan_status(novel_id, "completed")

            # Invalidate alias cache so the new dictionary is picked up
            from src.services.alias_resolver import invalidate_alias_cache
            invalidate_alias_cache(novel_id)

            logger.info(
                "预扫描完成: %d 个实体已写入词典, novel_id=%s",
                len(candidates), novel_id,
            )
            return candidates

        except Exception:
            logger.error("预扫描失败: novel_id=%s", novel_id, exc_info=True)
            await entity_dictionary_store.update_prescan_status(novel_id, "failed")
            raise

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    async def _load_chapters(
        self, novel_id: str
    ) -> tuple[list[str], list[str]]:
        """Load all chapter contents and titles.

        主应用故事：正文来自 Postgres（HTML 现剥纯文本）。
        legacy novel：analyzer_chapters 直读。
        """
        from src.db import main_app_bridge
        from src.services.analysis_service.support import _is_front_back_matter

        story_id = main_app_bridge.to_main_story_id(novel_id)
        if story_id is not None:
            pg_chapters = await main_app_bridge.fetch_chapters(story_id)
            filtered = [
                c for c in pg_chapters
                if not _is_front_back_matter(c.get("title") or "")
            ] or pg_chapters
            chapters = [
                main_app_bridge.html_to_plain(c.get("novel_content"))
                for c in filtered
            ]
            titles = [c.get("title") or "" for c in filtered]
            return chapters, titles

        async with async_session() as session:
            result = await session.execute(
                select(AnalyzerChapter.title, AnalyzerChapter.content)
                .where(AnalyzerChapter.novel_id == novel_id)
                .order_by(AnalyzerChapter.chapter_num)
            )
            rows = result.fetchall()
            filtered_rows = [
                row for row in rows
                if not _is_front_back_matter(row._mapping["title"] or "")
            ] or rows
            chapters = [row._mapping["content"] for row in filtered_rows]
            titles = [row._mapping["title"] for row in filtered_rows]
            return chapters, titles

    # ------------------------------------------------------------------
    # Phase 1: Statistical scan (all sync, run via to_thread)
    # ------------------------------------------------------------------
