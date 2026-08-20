"""WorldStructure REST routes (all except /rebuild-hierarchy)."""

import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from src.db import novel_store, world_structure_store, world_structure_override_store

from .helpers import _count_roots, _sse
from .rebuild import rebuild_hierarchy
from .schemas import HierarchyChangesRequest, OverridesBatch

logger = logging.getLogger("src.api.routes.world_structure")

router = APIRouter(prefix="/novels/{novel_id}/world-structure", tags=["world-structure"])


@router.get("")
async def get_world_structure(novel_id: str):
    """Return the WorldStructure for a novel (with overrides applied)."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    ws = await world_structure_store.load_with_overrides(novel_id)
    return ws.model_dump()


@router.get("/overrides")
async def get_overrides(novel_id: str):
    """Return all user overrides for this novel's world structure."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    overrides = await world_structure_override_store.load_overrides(novel_id)
    return {"overrides": overrides}


@router.put("/overrides")
async def save_overrides(novel_id: str, body: OverridesBatch):
    """Save a batch of overrides and return the merged WorldStructure."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    valid_types = {"location_region", "location_layer", "location_parent", "location_tier", "add_portal", "delete_portal"}
    for item in body.overrides:
        if item.override_type not in valid_types:
            raise HTTPException(
                status_code=400,
                detail=f"无效的 override_type: {item.override_type}",
            )

    for item in body.overrides:
        await world_structure_override_store.save_override(
            novel_id, item.override_type, item.override_key, item.override_json,
        )

    # Invalidate layout cache since structure changed
    await world_structure_store.delete_layer_layouts(novel_id)

    ws = await world_structure_store.load_with_overrides(novel_id)
    return ws.model_dump()


# 原文件顺序: save_overrides 之后、apply_hierarchy_changes 之前
router.post("/rebuild-hierarchy")(rebuild_hierarchy)


@router.post("/apply-hierarchy-changes")
async def apply_hierarchy_changes(novel_id: str, body: HierarchyChangesRequest):
    """Apply user-selected hierarchy changes to the WorldStructure."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    ws = await world_structure_store.load(novel_id)
    if not ws:
        raise HTTPException(status_code=404, detail="WorldStructure 不存在，请先分析小说")

    old_count = len(ws.location_parents)

    for change in body.changes:
        if change.new_parent:
            ws.location_parents[change.location] = change.new_parent
        elif change.location in ws.location_parents:
            del ws.location_parents[change.location]

    # Save consolidated tiers to keep them in sync with new parents
    if body.location_tiers is not None:
        ws.location_tiers = body.location_tiers

    # ── Re-detect layers (clean stale instances, detect realms/pockets) ──
    from src.services.world_structure_agent import (
        WorldStructureAgent,
        _INSTANCE_NAME_KEYWORDS,
        _INSTANCE_TYPE_KEYWORDS as _itk_apply,
    )
    from src.models.world_structure import MapLayer, LayerType

    _apply_agent = WorldStructureAgent(novel_id)
    _apply_agent.structure = ws

    # Load user overrides to respect them
    _apply_overrides = await world_structure_override_store.load_overrides(novel_id)
    for ov in _apply_overrides:
        _apply_agent._overridden_keys.add((ov["override_type"], ov["override_key"]))

    # Remove stale instance_* layers AND orphaned LLM-created duplicate layers
    # (e.g., LLM creates layer "灵界" while keyword detection creates "lingworld")
    _keyword_layer_ids = set()
    from src.services.world_structure_agent import _REALM_LAYER_KEYWORDS
    for _, (lid, _) in _REALM_LAYER_KEYWORDS.items():
        _keyword_layer_ids.add(lid)
    _keyword_layer_ids.update({"celestial", "underworld", "overworld"})

    # Collect IDs of layers to remove: stale instances + orphaned Chinese-named realms
    _active_layer_ids = set(ws.location_layer_map.values())
    stale_ids: set[str] = set()
    for l in ws.layers:
        if l.layer_id.startswith("instance_"):
            stale_ids.add(l.layer_id)
        elif (
            l.layer_id not in _keyword_layer_ids
            and l.layer_id != "overworld"
            and l.layer_id not in _active_layer_ids
        ):
            # Orphaned layer (no locations assigned to it)
            stale_ids.add(l.layer_id)

    if stale_ids:
        ws.layers = [l for l in ws.layers if l.layer_id not in stale_ids]
        for _ln, _lid in list(ws.location_layer_map.items()):
            if _lid in stale_ids:
                ws.location_layer_map[_ln] = "overworld"

    # Build location type lookup from chapter_facts
    _loc_types: dict[str, str] = {}
    try:
        from src.db import chapter_fact_store as _cfs_apply
        _all_facts = await _cfs_apply.get_all_chapter_facts(novel_id)
        for _f in _all_facts:
            for _loc in _f.get("locations", []):
                _ln = _loc.get("name", "")
                if _ln and _ln not in _loc_types:
                    _loc_types[_ln] = _loc.get("type", "")
    except Exception:
        pass

    # Re-detect all locations
    _layer_changes = 0
    for _ln in set(ws.location_tiers.keys()):
        if ("location_layer", _ln) in _apply_agent._overridden_keys:
            continue
        _lt = _loc_types.get(_ln, "")
        _new_layer = _apply_agent._detect_layer(_ln, _lt)
        if _new_layer:
            _apply_agent._ensure_layer_exists(_new_layer)
            if ws.location_layer_map.get(_ln) != _new_layer:
                ws.location_layer_map[_ln] = _new_layer
                _layer_changes += 1
        else:
            # Check instance keywords (name or type)
            _is_inst = (
                _apply_agent._is_instance_detection_enabled()
                and (
                    any(kw in _ln for kw in _INSTANCE_NAME_KEYWORDS)
                    or any(kw in _lt for kw in _itk_apply)
                )
            )
            if _is_inst:
                _pockets_id = "pockets"
                if not _apply_agent._has_layer(_pockets_id):
                    ws.layers.append(MapLayer(
                        layer_id=_pockets_id, name="副本/秘境",
                        layer_type=LayerType.pocket,
                        description="秘境、禁地、洞天、幻境等独立空间",
                    ))
                if ws.location_layer_map.get(_ln) != _pockets_id:
                    ws.location_layer_map[_ln] = _pockets_id
                    _layer_changes += 1
            elif ws.location_layer_map.get(_ln, "overworld") != "overworld":
                ws.location_layer_map[_ln] = "overworld"
                _layer_changes += 1

    logger.info("Layer re-detection during apply: %d stale cleared, %d reassigned",
                len(stale_ids), _layer_changes)

    # Cycle detection — user-selected changes may create cycles
    _apply_cycles = _apply_agent._detect_and_break_cycles(ws.location_parents)
    if _apply_cycles:
        logger.warning("Apply: broke %d cycles from user-selected changes", _apply_cycles)

    # Parent layer propagation — child inherits parent's non-overworld layer.
    # Also corrects mismatches: if child's keyword-detected layer differs from
    # parent's layer, parent's layer wins (e.g., "三颗太阳" keyword→solarsystem
    # but parent="三体星系"→trisolaris, so child should be trisolaris).
    _layer_propagated = 0
    _prop_changed = True
    _prop_passes = 5
    while _prop_changed and _prop_passes > 0:
        _prop_changed = False
        _prop_passes -= 1
        for _child, _parent in ws.location_parents.items():
            c_layer = ws.location_layer_map.get(_child, "overworld")
            p_layer = ws.location_layer_map.get(_parent, "overworld")
            if p_layer != "overworld" and c_layer != p_layer:
                ws.location_layer_map[_child] = p_layer
                _prop_changed = True
                _layer_propagated += 1
    if _layer_propagated:
        logger.info("Layer propagation during apply: %d locations inherited parent layer",
                    _layer_propagated)

    new_count = len(ws.location_parents)
    root_count, final_roots = _count_roots(ws.location_parents)

    await world_structure_store.save(novel_id, ws)

    # Invalidate layout cache since hierarchy changed
    await world_structure_store.delete_layer_layouts(novel_id)

    # Clear map coordinate overrides for affected locations so they get
    # repositioned by the constraint solver based on the new hierarchy.
    # Skip locked overrides (constraint_type='locked') — those are user-pinned.
    affected_locs = {c.location for c in body.changes}
    if affected_locs:
        from sqlalchemy import text

        from src.db.database import get_connection

        conn = await get_connection()
        try:
            loc_params = {f"loc{i}": loc for i, loc in enumerate(sorted(affected_locs))}
            placeholders = ",".join(f":{k}" for k in loc_params)
            await conn.execute(
                text(
                    f"DELETE FROM analyzer_map_user_overrides WHERE novel_id = :novel_id "
                    f"AND location_name IN ({placeholders}) "
                    f"AND (constraint_type IS NULL OR constraint_type != 'locked')"
                ),
                {"novel_id": novel_id, **loc_params},
            )
            await conn.commit()
        finally:
            await conn.close()

    logger.info(
        "Applied %d hierarchy changes for %s: %d → %d parents, %d roots",
        len(body.changes), novel_id, old_count, new_count, root_count,
    )
    return {
        "status": "ok",
        "old_parent_count": old_count,
        "new_parent_count": new_count,
        "root_count": root_count,
        "roots": final_roots[:20],
    }


@router.delete("/overrides/{override_id}")
async def delete_override(novel_id: str, override_id: int):
    """Delete a specific override and return the updated WorldStructure."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    deleted = await world_structure_override_store.delete_override(novel_id, override_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Override 不存在")

    # Invalidate layout cache
    await world_structure_store.delete_layer_layouts(novel_id)

    ws = await world_structure_store.load_with_overrides(novel_id)
    return ws.model_dump()


@router.post("/spatial-completion")
async def spatial_completion(novel_id: str):
    """Run spatial completion agent with SSE progress streaming.

    Detects cross-chapter spatial gaps and uses LLM to fill them.
    Results stored in WorldStructure.completed_spatial_relations.
    """
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    ws = await world_structure_store.load(novel_id)
    if not ws:
        raise HTTPException(status_code=404, detail="WorldStructure 不存在，请先分析小说")

    async def event_stream():
        try:
            from src.services.spatial_completion_agent import SpatialCompletionAgent

            agent = SpatialCompletionAgent(novel_id)
            collected: list[str] = []

            async def collect_emit(stage: str, message: str, **extra):
                collected.append(_sse(stage, message, **extra))

            await agent.run(progress_callback=collect_emit)

            for event in collected:
                yield event

            # Invalidate layout cache so next map load uses new spatial data
            await world_structure_store.delete_layer_layouts(novel_id)

        except Exception as e:
            logger.error("Spatial completion failed for %s", novel_id, exc_info=True)
            yield _sse("error", f"空间补全失败: {str(e)[:200]}")

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── Topology quality metrics (v0.63.0 Story 1.3) ────────────────────


@router.get("/topology-metrics")
async def get_topology_metrics(novel_id: str):
    """Compute topology quality metrics against golden standard datasets.

    Returns metrics comparing the novel's location_parents with the
    golden standard (if the novel matches a known golden standard title).
    Always returns root_count and orphan_rate even without golden standard.
    """
    import json as _json
    from pathlib import Path
    from src.utils.topology_metrics import compute_topology_metrics

    ws = await world_structure_store.load(novel_id)
    if not ws or not ws.location_parents:
        raise HTTPException(status_code=404, detail="无层级数据")

    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    title = novel.get("title", "")
    predicted = dict(ws.location_parents)

    # Try to match a golden standard dataset
    # 拆包后文件下沉一层(routes/world_structure/routes.py),故多一个 .parent
    fixtures_dir = Path(__file__).parent.parent.parent.parent.parent / "tests" / "fixtures"
    golden_file = None
    if "西游" in title:
        golden_file = fixtures_dir / "golden_standard_journey_to_west.json"
    elif "红楼" in title:
        golden_file = fixtures_dir / "golden_standard_dream_of_red_chamber.json"

    if golden_file and golden_file.exists():
        with open(golden_file, encoding="utf-8") as f:
            golden_data = _json.load(f)
        golden_locations = golden_data["locations"]
        metrics = compute_topology_metrics(predicted, golden_locations)
        metrics["golden_standard"] = golden_data.get("_meta", {}).get("novel", "unknown")
        metrics["golden_location_count"] = len(golden_locations)
    else:
        # No golden standard: compute structural metrics only
        all_children = set(predicted.keys())
        all_locations = all_children | set(predicted.values())
        roots = all_locations - all_children
        metrics = {
            "parent_precision": None,
            "parent_recall": None,
            "chain_accuracy": None,
            "root_count": len(roots),
            "orphan_rate": None,
            "golden_standard": None,
            "golden_location_count": 0,
        }

    metrics["predicted_location_count"] = len(predicted)
    return metrics


# ── v2 rebuild endpoint (GeoOrchestrator) ──────────────────────

@router.post("/rebuild-hierarchy-v2")
async def rebuild_hierarchy_v2(novel_id: str):
    """Rebuild hierarchy using GeoOrchestrator (snapshot-based pipeline).

    SSE-compatible with v1 format. Adds version_history in final event.
    Uses parallel endpoint so v1 remains available as fallback.
    """
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    ws = await world_structure_store.load(novel_id)
    if not ws:
        raise HTTPException(status_code=404, detail="WorldStructure 不存在，请先分析小说")

    async def event_stream():
        try:
            from src.services.geo_skills.orchestrator import GeoOrchestrator
            from src.services.geo_skills.vote_builder import VoteBuilder
            from src.services.geo_skills.edmonds_resolver import EdmondsResolver
            from src.services.geo_skills.knowledge_prior import KnowledgePrior
            from src.services.geo_skills.reviewer_skill import ReviewerSkill
            from src.services.geo_skills.tier_classifier import TierClassifier
            from src.services.geo_skills.suffix_normalizer import SuffixNormalizer
            from src.services.geo_skills.snapshot import HierarchyMetrics

            title = novel.get("title", "")

            # Build orchestrator with full skill pipeline
            orch = GeoOrchestrator(novel_id)
            # Incremental pipeline: respect LLM extraction + targeted fixes
            # Lean pipeline: no LLM dependencies, completes in <1s
            # v0.71.1: SuffixNormalizer runs LAST so its variant merges
            # (乌斯藏国界→乌斯藏国, 石头城→都中 etc.) have the final say.
            # Running before Edmonds allowed name-containment/vote weights
            # to re-override the merges.
            orch.add_skill("tier", TierClassifier(novel_id))
            orch.add_skill("votes", VoteBuilder(novel_id))
            orch.add_skill("prior", KnowledgePrior(novel_title=title))
            orch.add_skill("edmonds", EdmondsResolver())
            orch.add_skill("suffix", SuffixNormalizer())

            # Run pipeline, convert ProgressEvents to SSE
            async for event in orch.run():
                extra = event.extra or {}
                yield _sse(event.stage, event.message, **extra)

            # Apply to WorldStructure
            apply_result = await orch.apply_to_world_structure()
            yield _sse("apply", f"已应用到 WorldStructure (v{apply_result.get('version', '?')})")

            # Version history (for paper tracking)
            history = await orch.get_version_history()
            yield _sse("history", "版本历史", versions=history)

        except Exception as e:
            logger.error("Hierarchy rebuild v2 failed for %s", novel_id, exc_info=True)
            yield _sse("error", f"重建失败: {str(e)[:200]}")

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/hierarchy-versions")
async def get_hierarchy_versions(novel_id: str):
    """Get snapshot version history with metrics (for paper tracking)."""
    from src.services.geo_skills.snapshot_store import SnapshotStore
    store = SnapshotStore()
    versions = await store.list_versions(novel_id)
    return {"versions": versions}


@router.post("/hierarchy-rollback")
async def rollback_hierarchy(novel_id: str, version: int):
    """Rollback hierarchy to a specific snapshot version."""
    from src.services.geo_skills.snapshot_store import SnapshotStore
    from src.services.geo_skills.orchestrator import GeoOrchestrator

    store = SnapshotStore()
    snap = await store.rollback(novel_id, version)
    if not snap:
        raise HTTPException(status_code=404, detail=f"Version {version} not found")

    # Apply rolled-back snapshot to WorldStructure
    orch = GeoOrchestrator(novel_id)
    result = await orch.apply_to_world_structure()

    return {
        "status": "ok",
        "rolled_back_to": version,
        "new_version": snap.version,
        "metrics": result.get("metrics", {}),
    }
