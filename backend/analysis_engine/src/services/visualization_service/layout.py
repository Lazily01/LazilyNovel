from __future__ import annotations

import asyncio
import logging
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import text

from src.db import world_structure_store
from src.db.database import get_connection, jsonb_bind
from src.infra.config import DATA_DIR
from src.models.chapter_fact import ChapterFact
from src.models.world_structure import LayerType
from src.services.alias_resolver import build_alias_map
from src.services.conflict_detector import (
    _detect_direction_conflicts,
    _detect_distance_conflicts,
    _detect_location_conflicts,
)
from src.services.geo_resolver import (
    auto_resolve as geo_auto_resolve,
    place_unresolved_geo_coords,
)
from src.services.map_layout_service import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    SPATIAL_SCALE_CANVAS,
    ConstraintSolver,
    _layout_regions,
    compute_chapter_hash,
    compute_layered_layout,
    generate_landmasses,
    generate_rivers,
    generate_roads,
    generate_terrain,
    generate_voronoi_boundaries,
    layout_to_list,
    place_unresolved_near_neighbors,
)
from src.services.relation_utils import normalize_relation_type
from src.services.world_structure_agent import WorldStructureAgent
from src.extraction.fact_validator import _LOCATION_NAME_NORMALIZE

logger = logging.getLogger(__name__)

def _build_ws_summary(ws) -> dict:
    """Build a concise world_structure summary for the API response."""
    layer_summaries = []
    for layer in ws.layers:
        # Count locations assigned to this layer
        loc_count = sum(
            1 for lid in ws.location_layer_map.values()
            if lid == layer.layer_id
        )
        # Merge layers with ≤1 location into the main world (except overworld)
        merged = (
            layer.layer_id != "overworld"
            and loc_count <= 1
        )
        layer_summaries.append({
            "layer_id": layer.layer_id,
            "name": layer.name,
            "layer_type": layer.layer_type.value if hasattr(layer.layer_type, "value") else str(layer.layer_type),
            "location_count": loc_count,
            "region_count": len(layer.regions),
            "merged": merged,
        })
    return {"layers": layer_summaries}


async def _load_cached_layer_layout(
    novel_id: str, layer_id: str, chapter_hash: str,
) -> dict | None:
    """Load a cached layer layout from the layer_layouts table."""
    return await world_structure_store.load_layer_layout(
        novel_id, layer_id, chapter_hash,
    )


async def _save_cached_layer_layout(
    novel_id: str, layer_id: str, chapter_hash: str,
    layout_items: list[dict], layout_mode: str,
) -> None:
    """Cache a layer layout to the layer_layouts table."""
    await world_structure_store.save_layer_layout(
        novel_id, layer_id, chapter_hash,
        layout_items,
        layout_mode,
    )


async def _load_user_overrides(novel_id: str) -> dict[str, tuple[float, float]]:
    """Load user-adjusted coordinates for a novel."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "SELECT location_name, x, y FROM analyzer_map_user_overrides "
                "WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        rows = result.fetchall()
        return {row[0]: (row[1], row[2]) for row in rows}
    finally:
        await conn.close()


async def _load_locked_parents(novel_id: str) -> dict[str, str]:
    """Load locked parent assignments from user overrides."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "SELECT location_name, locked_parent FROM analyzer_map_user_overrides "
                "WHERE novel_id = :novel_id AND constraint_type = 'locked' AND locked_parent IS NOT NULL"
            ),
            {"novel_id": novel_id},
        )
        rows = result.fetchall()
        return {row[0]: row[1] for row in rows}
    finally:
        await conn.close()


async def save_user_override(
    novel_id: str, location_name: str, x: float, y: float,
    *, lat: float | None = None, lng: float | None = None,
    constraint_type: str = "position", locked_parent: str | None = None,
) -> None:
    """Save or update a user coordinate override and invalidate layout cache."""
    conn = await get_connection()
    try:
        await conn.execute(
            text(
                """
                INSERT INTO analyzer_map_user_overrides
                   (novel_id, location_name, x, y, lat, lng, constraint_type, locked_parent, updated_at)
                VALUES (:novel_id, :location_name, :x, :y, :lat, :lng, :constraint_type, :locked_parent, NOW())
                ON CONFLICT (novel_id, location_name)
                DO UPDATE SET x=EXCLUDED.x, y=EXCLUDED.y,
                              lat=EXCLUDED.lat, lng=EXCLUDED.lng,
                              constraint_type=EXCLUDED.constraint_type,
                              locked_parent=EXCLUDED.locked_parent,
                              updated_at=NOW()
                """
            ),
            {
                "novel_id": novel_id,
                "location_name": location_name,
                "x": x,
                "y": y,
                "lat": lat,
                "lng": lng,
                "constraint_type": constraint_type,
                "locked_parent": locked_parent,
            },
        )
        # Invalidate all cached layouts for this novel
        await conn.execute(
            text("DELETE FROM analyzer_map_layouts WHERE novel_id = :novel_id"),
            {"novel_id": novel_id},
        )
        await conn.commit()
    finally:
        await conn.close()


async def _load_geo_overrides(novel_id: str) -> dict[str, tuple[float, float]]:
    """Load user-adjusted geographic (lat/lng) overrides for a novel."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "SELECT location_name, lat, lng FROM analyzer_map_user_overrides "
                "WHERE novel_id = :novel_id AND lat IS NOT NULL AND lng IS NOT NULL"
            ),
            {"novel_id": novel_id},
        )
        rows = result.fetchall()
        return {row[0]: (row[1], row[2]) for row in rows}
    finally:
        await conn.close()


async def invalidate_layout_cache(novel_id: str) -> None:
    """Invalidate layout cache when chapter facts are updated.

    Preserves the satisfaction baseline for quality regression comparison.
    """
    conn = await get_connection()
    try:
        # Save the old satisfaction as baseline before deleting the cache
        result = await conn.execute(
            text(
                "SELECT satisfaction_json FROM analyzer_map_layouts "
                "WHERE novel_id = :novel_id ORDER BY created_at DESC LIMIT 1"
            ),
            {"novel_id": novel_id},
        )
        row = result.fetchone()
        old_satisfaction = row[0] if row and row[0] else None

        await conn.execute(
            text("DELETE FROM analyzer_map_layouts WHERE novel_id = :novel_id"),
            {"novel_id": novel_id},
        )

        # Store baseline in a sentinel row that will be overwritten on next compute
        if old_satisfaction:
            await conn.execute(
                jsonb_bind(
                    """
                    INSERT INTO analyzer_map_layouts
                        (novel_id, chapter_hash, layout_json, layout_mode, satisfaction_json, created_at)
                    VALUES (:novel_id, '__baseline__', :layout_json, 'baseline', :satisfaction_json, NOW())
                    """,
                    "layout_json",
                    "satisfaction_json",
                ),
                {
                    "novel_id": novel_id,
                    "layout_json": [],
                    "satisfaction_json": old_satisfaction,
                },
            )

        await conn.commit()
    finally:
        await conn.close()
    # Also invalidate layer-level layout cache
    await world_structure_store.delete_layer_layouts(novel_id)


async def _compute_or_load_layout(
    novel_id: str,
    chapter_hash: str,
    locations: list[dict],
    spatial_constraints: list[dict],
    first_chapter: dict[str, int] | None = None,
    location_region_bounds: dict[str, tuple[float, float, float, float]] | None = None,
) -> tuple[list[dict], str, str | None, dict | None]:
    """Load cached layout or compute a new one.

    Returns (layout_list, layout_mode, terrain_url, satisfaction_or_None).
    """
    # Try loading from cache
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "SELECT layout_json, layout_mode, terrain_path, satisfaction_json "
                "FROM analyzer_map_layouts WHERE novel_id = :novel_id AND chapter_hash = :chapter_hash"
            ),
            {"novel_id": novel_id, "chapter_hash": chapter_hash},
        )
        row = result.fetchone()
        if row:
            layout_data = row[0]  # JSONB,直接为 list
            terrain_path = row[1]
            terrain_url = f"/api/novels/{novel_id}/map/terrain" if terrain_path else None
            cached_satisfaction = row[3] if row[3] else None
            return layout_data, row[2], terrain_url, cached_satisfaction
    finally:
        await conn.close()

    if not locations:
        return [], "hierarchy", None, None

    # Load user overrides
    user_overrides = await _load_user_overrides(novel_id)

    # Compute layout in thread pool to avoid blocking the event loop
    solver = ConstraintSolver(
        locations, spatial_constraints, user_overrides,
        first_chapter=first_chapter,
        location_region_bounds=location_region_bounds,
    )
    layout_coords, layout_mode, satisfaction = await asyncio.to_thread(solver.solve)
    layout_data = layout_to_list(layout_coords, locations)

    # Generate terrain image in thread pool (all non-geographic modes)
    terrain_path = None
    if len(layout_coords) >= 3:
        terrain_path = await asyncio.to_thread(
            generate_terrain, locations, layout_coords, novel_id
        )

    terrain_url = f"/api/novels/{novel_id}/map/terrain" if terrain_path else None

    # Load quality baseline (from previous analysis) and compute diff
    conn = await get_connection()
    try:
        # Check for baseline row saved during invalidation
        result = await conn.execute(
            text(
                "SELECT satisfaction_json FROM analyzer_map_layouts "
                "WHERE novel_id = :novel_id AND chapter_hash = '__baseline__'"
            ),
            {"novel_id": novel_id},
        )
        baseline_row = result.fetchone()
        if baseline_row and baseline_row[0] and satisfaction:
            baseline = baseline_row[0]  # JSONB,直接为 dict
            # Compute quality diff
            old_sat = baseline.get("total_satisfaction", 0)
            new_sat = satisfaction.get("total_satisfaction", 0)
            old_cnt = baseline.get("total_constraints", 0)
            new_cnt = satisfaction.get("total_constraints", 0)
            satisfaction["quality_baseline"] = {
                "previous_satisfaction": old_sat,
                "previous_constraints": old_cnt,
                "satisfaction_delta": round(new_sat - old_sat, 4),
                "constraints_delta": new_cnt - old_cnt,
            }
            # Clean up baseline row
            await conn.execute(
                text(
                    "DELETE FROM analyzer_map_layouts "
                    "WHERE novel_id = :novel_id AND chapter_hash = '__baseline__'"
                ),
                {"novel_id": novel_id},
            )

        # Cache the result (including satisfaction for quality baseline tracking)
        await conn.execute(
            jsonb_bind(
                """
                INSERT INTO analyzer_map_layouts
                    (novel_id, chapter_hash, layout_json, layout_mode, terrain_path, satisfaction_json, created_at)
                VALUES (:novel_id, :chapter_hash, :layout_json, :layout_mode, :terrain_path, :satisfaction_json, NOW())
                ON CONFLICT (novel_id, chapter_hash)
                DO UPDATE SET layout_json=EXCLUDED.layout_json, layout_mode=EXCLUDED.layout_mode,
                              terrain_path=EXCLUDED.terrain_path, satisfaction_json=EXCLUDED.satisfaction_json,
                              created_at=NOW()
                """,
                "layout_json",
                "satisfaction_json",
            ),
            {
                "novel_id": novel_id,
                "chapter_hash": chapter_hash,
                "layout_json": layout_data,
                "layout_mode": layout_mode,
                "terrain_path": terrain_path,
                "satisfaction_json": satisfaction,
            },
        )
        await conn.commit()
    finally:
        await conn.close()

    return layout_data, layout_mode, terrain_url, satisfaction


# ── Timeline (Events) ────────────────────────────


_ITEM_NOISE_ACTIONS = {"出现", "存在", "提及"}
_MIN_APPEARANCE_CHAPTERS = 3  # characters must appear in ≥ N chapters to get a 登场 event
_MAJOR_PARTICIPANT_THRESHOLD = 5  # ≥ N participants → is_major
