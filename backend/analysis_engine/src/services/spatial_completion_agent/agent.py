"""SpatialCompletionAgent:跨章节空间缺口检测 + LLM 补全(由原单文件拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403
from .facts_context import FactsContextMixin
from .gaps import GapDetectionMixin
from .llm_complete import LlmCompleteMixin
from .postprocess import PostprocessMixin

class SpatialCompletionAgent(
    FactsContextMixin,
    GapDetectionMixin,
    LlmCompleteMixin,
    PostprocessMixin,
):
    """Cross-chapter spatial relation completion via LLM."""
    def __init__(self, novel_id: str):
        self.novel_id = novel_id
        self._prompt_name = "spatial_completion"

    async def run(self, progress_callback=None) -> dict:
        """Run full spatial completion pipeline.

        Args:
            progress_callback: async callable(stage, message, **extra) for SSE progress

        Returns:
            dict with completion stats
        """
        async def _emit(stage: str, message: str, **extra):
            if progress_callback:
                await progress_callback(stage, message, **extra)

        await _emit("init", "加载分析数据...")

        # Load all chapter facts
        facts = await self._load_all_facts()
        if not facts:
            await _emit("done", "无章节数据，跳过空间补全")
            return {"status": "skipped", "reason": "no_facts"}

        # Load world structure
        ws = await world_structure_store.load(self.novel_id)
        if ws is None:
            await _emit("done", "无世界结构数据，跳过空间补全")
            return {"status": "skipped", "reason": "no_world_structure"}

        # Build location context
        loc_context = self._build_location_context(facts, ws)
        existing_relations = self._collect_existing_relations(facts)

        await _emit("gaps", f"检测空间关系缺口... ({len(loc_context['locations'])} 个地点)")

        # Three-stage gap detection
        gaps = self._detect_gaps(facts, loc_context, existing_relations, ws)
        total_gaps = len(gaps)
        await _emit("gaps", f"发现 {total_gaps} 个需要补全的地点对")

        if not gaps:
            await _emit("done", "无需补全")
            return {"status": "completed", "gaps_found": 0, "relations_added": 0}

        # LLM completion
        await _emit("llm", f"LLM 空间关系补全 (最多 {min(MAX_LLM_BATCHES, (total_gaps + PAIRS_PER_BATCH - 1) // PAIRS_PER_BATCH)} 批)...")

        new_relations = await self._llm_complete(
            gaps, loc_context, existing_relations, _emit,
        )

        await _emit("filter", f"矛盾检测 + 置信度过滤... ({len(new_relations)} 条候选)")

        # Filter: contradiction detection + confidence threshold
        filtered = self._filter_relations(new_relations, existing_relations)

        # Cap at MAX_COMPLETED_RELATIONS
        if len(filtered) > MAX_COMPLETED_RELATIONS:
            # Sort by confidence (high first), then by evidence count
            conf_rank = {"high": 3, "medium": 2, "low": 1}
            filtered.sort(key=lambda r: conf_rank.get(r["confidence"], 0), reverse=True)
            filtered = filtered[:MAX_COMPLETED_RELATIONS]

        # Semantic layer review (only if there are unassigned locations)
        layer_changes = {}
        unassigned = self._find_unassigned_locations(ws, loc_context)
        if unassigned:
            await _emit("layers", f"语义分层审校... ({len(unassigned)} 个待审地点)")
            layer_changes = await self._review_layers(unassigned, loc_context, _emit)

        # Persist results
        ws.completed_spatial_relations = [
            {
                "source": r.get("source", ""),
                "target": r.get("target", ""),
                "relation_type": r.get("relation_type", ""),
                "value": r.get("value", ""),
                "confidence": r.get("confidence", "medium"),
                "evidence_chapters": r.get("evidence_chapters", []),
            }
            for r in filtered
        ]

        # Apply layer changes
        for loc_name, layer_id in layer_changes.items():
            ws.location_layer_map[loc_name] = layer_id

        await world_structure_store.save(self.novel_id, ws)

        stats = {
            "status": "completed",
            "gaps_found": total_gaps,
            "relations_added": len(filtered),
            "layer_changes": len(layer_changes),
        }
        await _emit("done", f"空间补全完成: 新增 {len(filtered)} 条关系, {len(layer_changes)} 个层调整",
                     result=stats)
        return stats