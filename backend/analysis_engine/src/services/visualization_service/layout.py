# ─────────────────────────────────────────────────────────────────────────────
# ⚠️ ADR-0002 冻结区（2026-09-03 决策 · 09-04 修订口径）
# 本模块封版：不新增功能、不做重构（影响使用的 bug 照常修）。
# 范围与解冻条件 → docs/adr/ADR-0002-freeze-geo-map-subsystem.md
# 归档方案（A 档，**尚未执行**）→ docs/reviews/10-geo-archive-impact-inventory.md
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging


from src.db import world_structure_store
from src.services.map_layout_service import (
    ConstraintSolver,
    generate_terrain,
    layout_to_list,
)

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
    return {
        "layers": layer_summaries,
        # 地理形态：realistic → 前端用纸面装饰（不画噪声地形/假海岸线）
        "geo_type": getattr(ws, "geo_type", None),
        "novel_genre_hint": getattr(ws, "novel_genre_hint", None),
        "spatial_scale": getattr(ws, "spatial_scale", None),
    }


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
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerMapUserOverride
    from src.db.database import async_session

    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    AnalyzerMapUserOverride.location_name,
                    AnalyzerMapUserOverride.x,
                    AnalyzerMapUserOverride.y,
                ).where(AnalyzerMapUserOverride.novel_id == novel_id)
            )
        ).all()
    return {r.location_name: (r.x, r.y) for r in rows}


async def _load_locked_parents(novel_id: str) -> dict[str, str]:
    """Load locked parent assignments from user overrides."""
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerMapUserOverride
    from src.db.database import async_session

    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    AnalyzerMapUserOverride.location_name,
                    AnalyzerMapUserOverride.locked_parent,
                ).where(
                    AnalyzerMapUserOverride.novel_id == novel_id,
                    AnalyzerMapUserOverride.constraint_type == "locked",
                    AnalyzerMapUserOverride.locked_parent.is_not(None),
                )
            )
        ).all()
    return {r.location_name: r.locked_parent for r in rows}


async def save_user_override(
    novel_id: str, location_name: str, x: float, y: float,
    *, lat: float | None = None, lng: float | None = None,
    constraint_type: str = "position", locked_parent: str | None = None,
) -> None:
    """Save or update a user coordinate override and invalidate layout cache."""
    from sqlalchemy import delete as sa_delete, func
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from shared.models.analyzer import AnalyzerMapLayout, AnalyzerMapUserOverride
    from src.db.database import async_session

    async with async_session() as session:
        await session.execute(
            pg_insert(AnalyzerMapUserOverride)
            .values(
                novel_id=novel_id,
                location_name=location_name,
                x=x,
                y=y,
                lat=lat,
                lng=lng,
                constraint_type=constraint_type,
                locked_parent=locked_parent,
            )
            .on_conflict_do_update(
                index_elements=["novel_id", "location_name"],
                set_={
                    "x": x,
                    "y": y,
                    "lat": lat,
                    "lng": lng,
                    "constraint_type": constraint_type,
                    "locked_parent": locked_parent,
                    "updated_at": func.now(),
                },
            )
        )
        # Invalidate all cached layouts for this novel
        await session.execute(
            sa_delete(AnalyzerMapLayout).where(AnalyzerMapLayout.novel_id == novel_id)
        )
        await session.commit()


async def _load_geo_overrides(novel_id: str) -> dict[str, tuple[float, float]]:
    """Load user-adjusted geographic (lat/lng) overrides for a novel."""
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerMapUserOverride
    from src.db.database import async_session

    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    AnalyzerMapUserOverride.location_name,
                    AnalyzerMapUserOverride.lat,
                    AnalyzerMapUserOverride.lng,
                ).where(
                    AnalyzerMapUserOverride.novel_id == novel_id,
                    AnalyzerMapUserOverride.lat.is_not(None),
                    AnalyzerMapUserOverride.lng.is_not(None),
                )
            )
        ).all()
    return {r.location_name: (r.lat, r.lng) for r in rows}


async def invalidate_layout_cache(novel_id: str) -> None:
    """Invalidate layout cache when chapter facts are updated.

    Preserves the satisfaction baseline for quality regression comparison.
    """
    from sqlalchemy import delete as sa_delete, select
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from shared.models.analyzer import AnalyzerMapLayout
    from src.db.database import async_session

    async with async_session() as session:
        # Save the old satisfaction as baseline before deleting the cache
        old_satisfaction = await session.scalar(
            select(AnalyzerMapLayout.satisfaction_json)
            .where(AnalyzerMapLayout.novel_id == novel_id)
            .order_by(AnalyzerMapLayout.created_at.desc())
            .limit(1)
        )

        await session.execute(
            sa_delete(AnalyzerMapLayout).where(AnalyzerMapLayout.novel_id == novel_id)
        )

        # Store baseline in a sentinel row that will be overwritten on next compute
        if old_satisfaction:
            await session.execute(
                pg_insert(AnalyzerMapLayout)
                .values(
                    novel_id=novel_id,
                    chapter_hash="__baseline__",
                    layout_json=[],
                    layout_mode="baseline",
                    satisfaction_json=old_satisfaction,
                )
                .on_conflict_do_update(
                    index_elements=["novel_id", "chapter_hash"],
                    set_={"satisfaction_json": old_satisfaction},
                )
            )

        await session.commit()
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
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerMapLayout
    from src.db.database import async_session

    async with async_session() as session:
        row = (
            await session.execute(
                select(AnalyzerMapLayout)
                .where(
                    AnalyzerMapLayout.novel_id == novel_id,
                    AnalyzerMapLayout.chapter_hash == chapter_hash,
                )
            )
        ).scalar_one_or_none()
    if row:
        layout_data = row.layout_json  # JSONB,直接为 list
        terrain_path = row.terrain_path
        terrain_url = f"/api/novels/{novel_id}/map/terrain" if terrain_path else None
        cached_satisfaction = row.satisfaction_json or None
        return layout_data, row.layout_mode, terrain_url, cached_satisfaction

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
    from sqlalchemy import delete as sa_delete, select
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from shared.models.analyzer import AnalyzerMapLayout
    from src.db.database import async_session

    async with async_session() as session:
        # Check for baseline row saved during invalidation
        baseline = await session.scalar(
            select(AnalyzerMapLayout.satisfaction_json).where(
                AnalyzerMapLayout.novel_id == novel_id,
                AnalyzerMapLayout.chapter_hash == "__baseline__",
            )
        )
        if baseline and satisfaction:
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
        await session.execute(
            sa_delete(AnalyzerMapLayout).where(
                AnalyzerMapLayout.novel_id == novel_id,
                AnalyzerMapLayout.chapter_hash == "__baseline__",
            )
        )

        # Cache the result (including satisfaction for quality baseline tracking)
        await session.execute(
            pg_insert(AnalyzerMapLayout)
            .values(
                novel_id=novel_id,
                chapter_hash=chapter_hash,
                layout_json=layout_data,
                layout_mode=layout_mode,
                terrain_path=terrain_path,
                satisfaction_json=satisfaction,
            )
            .on_conflict_do_update(
                index_elements=["novel_id", "chapter_hash"],
                set_={
                    "layout_json": layout_data,
                    "layout_mode": layout_mode,
                    "terrain_path": terrain_path,
                    "satisfaction_json": satisfaction,
                },
            )
        )
        await session.commit()

    return layout_data, layout_mode, terrain_url, satisfaction


# ── Timeline (Events) ────────────────────────────


_ITEM_NOISE_ACTIONS = {"出现", "存在", "提及"}
_MIN_APPEARANCE_CHAPTERS = 3  # characters must appear in ≥ N chapters to get a 登场 event
_MAJOR_PARTICIPANT_THRESHOLD = 5  # ≥ N participants → is_major
