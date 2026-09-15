"""Post-analysis background tasks: hierarchy rebuild + (guarded) spatial completion.

空间补全（LLM，最多 10 批 / 300s）**每本书只自动跑一次**，由
`WorldStructure.spatial_completion_done` 守卫 —— 2026-09-15 曾直接取消自动触发，
但那会让不看地图的书永远缺方位；改为「一次性自动 + 之后按需」。
手动入口始终可用：世界工作台的「智能重绘」→
POST /api/analysis/novels/{novel_id}/world-structure/spatial-completion。
层级重建保持每次都跑（零 LLM、确定性、<1s）。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging

from .connection import manager

logger = logging.getLogger(__name__)


class PostAnalysisMixin:

    async def _mark_spatial_completion_done(self, novel_id: str) -> None:
        """把「已尝试过空间补全」落到 WorldStructure（失败路径用）。"""
        try:
            from src.db import world_structure_store

            ws = await world_structure_store.load(novel_id)
            if ws is None or ws.spatial_completion_done:
                return
            ws.spatial_completion_done = True
            await world_structure_store.save(novel_id, ws)
        except Exception:
            logger.warning(
                "标记 spatial_completion_done 失败 for %s（下次分析可能重复尝试）",
                novel_id, exc_info=True,
            )

    async def _auto_spatial_completion(self, novel_id: str) -> None:
        """每本书**只自动跑一次**空间补全。

        守卫 `WorldStructure.spatial_completion_done`：
        - 已置位 → 直接返回（无守卫时每次分析都重跑：最多 10 批 LLM + 300s）
        - 手动入口不受本标记限制，任何时候都能重跑

        ⚠️ 失败/超时**也**置位。取舍：一本总是超时的书若保留标记，会在每次分析时重试、
        反复烧钱；置位后不再自动重试（warning 有日志、手动入口在），是刻意选择。
        """
        try:
            from src.db import world_structure_store

            ws = await world_structure_store.load(novel_id)
            if ws is None:
                logger.debug("auto spatial completion: %s 无 WorldStructure，跳过", novel_id)
                return
            if ws.spatial_completion_done:
                logger.debug("auto spatial completion: %s 已完成过，跳过", novel_id)
                return

            from src.services.spatial_completion_agent import SpatialCompletionAgent

            agent = SpatialCompletionAgent(novel_id)
            result = await asyncio.wait_for(agent.run(), timeout=300)
            # 成功路径由 agent 自己置位并保存；这里只记日志。
            logger.info(
                "Auto spatial completion for %s: %s (新增 %s 条)",
                novel_id, result.get("status", "unknown"), result.get("relations_added", "?"),
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Auto spatial completion timed out for %s (300s)；已标记完成，不再自动重试",
                novel_id,
            )
            await self._mark_spatial_completion_done(novel_id)
        except Exception:
            logger.warning(
                "Auto spatial completion failed for %s (non-fatal)；已标记完成，不再自动重试",
                novel_id, exc_info=True,
            )
            await self._mark_spatial_completion_done(novel_id)

    async def _auto_rebuild_hierarchy(self, novel_id: str) -> None:
        """Background task: rebuild hierarchy via Edmonds pipeline after analysis.

        Uses GeoOrchestrator v2 (TierClassifier → VoteBuilder → KnowledgePrior
        → EdmondsResolver). No LLM, deterministic, <1s. Automatically applies
        result to WorldStructure so the user gets a complete hierarchy
        without manual "智能重绘".
        """
        try:
            from src.db import novel_store
            from src.services.geo_skills.standard_pipeline import build_standard_orchestrator

            novel = await novel_store.get_novel(novel_id)
            title = novel.get("title", "") if novel else ""

            # 走标准管线工厂（6 个 Skill）—— 与手动「智能重绘」用同一条管线。
            # 此前这里只手工装配 4 个（tier/votes/prior/edmonds，**缺 suffix 与 consolidate**），
            # 于是自动重建出来的树明显劣于手动重建（根节点偏多、反向层级未修正、
            # 孤儿子地点未收养、地名后缀变体未合并）。详见 standard_pipeline.py 模块说明。
            orch = build_standard_orchestrator(novel_id, title)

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

