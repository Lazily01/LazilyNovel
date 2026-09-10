"""Post-analysis background tasks (hierarchy rebuild, spatial completion)."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging

from .connection import manager

logger = logging.getLogger(__name__)


class PostAnalysisMixin:

    async def _auto_rebuild_hierarchy(self, novel_id: str) -> None:
        """Background task: rebuild hierarchy via Edmonds pipeline after analysis.

        Uses GeoOrchestrator v2 (TierClassifier → VoteBuilder → KnowledgePrior
        → EdmondsResolver). No LLM, deterministic, <1s. Automatically applies
        result to WorldStructure so the user gets a complete hierarchy
        without manual "智能重绘".
        """
        try:
            from src.db import novel_store
            from src.services.geo_skills.orchestrator import GeoOrchestrator
            from src.services.geo_skills.tier_classifier import TierClassifier
            from src.services.geo_skills.vote_builder import VoteBuilder
            from src.services.geo_skills.knowledge_prior import KnowledgePrior
            from src.services.geo_skills.edmonds_resolver import EdmondsResolver

            novel = await novel_store.get_novel(novel_id)
            title = novel.get("title", "") if novel else ""

            orch = GeoOrchestrator(novel_id)
            orch.add_skill("tier", TierClassifier(novel_id))
            orch.add_skill("votes", VoteBuilder(novel_id))
            orch.add_skill("prior", KnowledgePrior(novel_title=title))
            orch.add_skill("edmonds", EdmondsResolver())

            # Consume all progress events (pipeline runs via async generator)
            async for event in orch.run():
                logger.debug("auto-rebuild %s: [%s] %s", novel_id, event.stage, event.message)

            # Apply to WorldStructure
            result = await orch.apply_to_world_structure()
            logger.info(
                # 键名要与 apply_to_world_structure 的返回值一致：
                # 它返回 new_parent_count（不是 new_parents），且失败时返回
                # {"error": ...}（没有 version 键）。用错键名会让日志永远打印
                # "v?, parents ?"，既看不到版本也看不出是失败分支 —— 排查时
                # 会误以为重建成功却没效果。
                "Auto hierarchy rebuild for %s: v%s, parents %s",
                novel_id,
                result.get("version", "?"),
                result.get("new_parent_count", result.get("error", "?")),
            )

            # Notify frontend that hierarchy was updated
            await manager.broadcast(novel_id, {
                "type": "hierarchy_updated",
                "message": "层级结构已自动重建",
                "version": result.get("version"),
            })

        except Exception:
            logger.warning(
                "Auto hierarchy rebuild failed for %s (non-fatal)",
                novel_id, exc_info=True,
            )

    async def _auto_spatial_completion(self, novel_id: str) -> None:
        """Background task: run spatial completion after analysis finishes."""
        try:
            from src.services.spatial_completion_agent import SpatialCompletionAgent
            agent = SpatialCompletionAgent(novel_id)
            result = await asyncio.wait_for(agent.run(), timeout=300)
            logger.info(
                "Auto spatial completion for %s: %s",
                novel_id, result.get("status", "unknown"),
            )
        except asyncio.TimeoutError:
            logger.warning("Auto spatial completion timed out for %s (300s)", novel_id)
        except Exception:
            logger.warning(
                "Auto spatial completion failed for %s (non-fatal)",
                novel_id, exc_info=True,
            )
