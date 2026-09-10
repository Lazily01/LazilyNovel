"""CRUD operations for analyzer_world_structures and analyzer_layer_layouts tables."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from sqlalchemy import delete as sa_delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerLayerLayout, AnalyzerWorldStructure
from src.db.database import async_session
from src.models.world_structure import Portal, WorldStructure

logger = logging.getLogger(__name__)


def _break_cycles(location_parents: dict[str, str]) -> int:
    """Break any cycles in location_parents in-place. Returns count of broken cycles."""
    checked: set[str] = set()
    broken = 0
    for start in list(location_parents):
        if start in checked:
            continue
        visited_set: set[str] = set()
        node = start
        while node in location_parents and node not in visited_set:
            visited_set.add(node)
            node = location_parents[node]
        checked.update(visited_set)
        if node in visited_set:
            # Cycle detected — break the edge FROM node
            del location_parents[node]
            broken += 1
    return broken


async def save(novel_id: str, structure: WorldStructure) -> None:
    """Insert or update a world structure for a novel."""
    # Safety net: break any cycles before persisting
    broken = _break_cycles(structure.location_parents)
    if broken:
        logger.warning(
            "Broke %d cycle(s) in location_parents before saving novel %s",
            broken, novel_id,
        )

    stmt = pg_insert(AnalyzerWorldStructure).values(
        novel_id=novel_id,
        structure_json=structure.model_dump(),
        updated_at=func.now(),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["novel_id"],
        set_={
            "structure_json": stmt.excluded.structure_json,
            "updated_at": func.now(),
        },
    )
    async with async_session() as session:
        await session.execute(stmt)
        await session.commit()


async def load(novel_id: str) -> WorldStructure | None:
    """Load the world structure for a novel. Returns Pydantic model or None."""
    async with async_session() as session:
        row = (
            await session.execute(
                select(AnalyzerWorldStructure.structure_json).where(
                    AnalyzerWorldStructure.novel_id == novel_id
                )
            )
        ).fetchone()
        if row is None:
            return None
        return WorldStructure.model_validate(row[0])


async def delete(novel_id: str) -> None:
    """Delete the world structure for a novel."""
    async with async_session() as session:
        await session.execute(
            sa_delete(AnalyzerWorldStructure).where(
                AnalyzerWorldStructure.novel_id == novel_id
            )
        )
        await session.commit()


async def save_layer_layout(
    novel_id: str,
    layer_id: str,
    chapter_hash: str,
    layout_json: str,
    layout_mode: str = "hierarchy",
    terrain_path: str | None = None,
) -> None:
    """Insert or update a cached layer layout."""
    stmt = pg_insert(AnalyzerLayerLayout).values(
        novel_id=novel_id,
        layer_id=layer_id,
        chapter_hash=chapter_hash,
        layout_json=layout_json,
        layout_mode=layout_mode,
        terrain_path=terrain_path,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["novel_id", "layer_id", "chapter_hash"],
        set_={
            "layout_json": stmt.excluded.layout_json,
            "layout_mode": stmt.excluded.layout_mode,
            "terrain_path": stmt.excluded.terrain_path,
            "created_at": func.now(),
        },
    )
    async with async_session() as session:
        await session.execute(stmt)
        await session.commit()


async def load_layer_layout(
    novel_id: str, layer_id: str, chapter_hash: str
) -> dict | None:
    """Load a cached layer layout. Returns parsed dict or None."""
    async with async_session() as session:
        row = (
            await session.execute(
                select(
                    AnalyzerLayerLayout.layout_json,
                    AnalyzerLayerLayout.layout_mode,
                    AnalyzerLayerLayout.terrain_path,
                    AnalyzerLayerLayout.created_at,
                ).where(
                    AnalyzerLayerLayout.novel_id == novel_id,
                    AnalyzerLayerLayout.layer_id == layer_id,
                    AnalyzerLayerLayout.chapter_hash == chapter_hash,
                )
            )
        ).fetchone()
        if row is None:
            return None
        d = dict(row._mapping)
        return {
            "layout": d["layout_json"],
            "layout_mode": d["layout_mode"],
            "terrain_path": d["terrain_path"],
            "created_at": d["created_at"],
        }


async def delete_layer_layouts(novel_id: str) -> None:
    """Delete all cached layer layouts for a novel (cache invalidation)."""
    async with async_session() as session:
        await session.execute(
            sa_delete(AnalyzerLayerLayout).where(AnalyzerLayerLayout.novel_id == novel_id)
        )
        await session.commit()


def _apply_overrides(ws: WorldStructure, overrides: list[dict]) -> WorldStructure:
    """Apply user overrides to a WorldStructure (pure function, no DB)."""
    for ov in overrides:
        ov_type = ov["override_type"]
        ov_key = ov["override_key"]
        ov_data = ov["override_json"]

        if ov_type == "location_region":
            # override_key = location name, override_json = {"region": "..."}
            new_region = ov_data.get("region", "")
            ws.location_region_map[ov_key] = new_region

        elif ov_type == "location_layer":
            # override_key = location name, override_json = {"layer_id": "..."}
            new_layer = ov_data.get("layer_id", "overworld")
            ws.location_layer_map[ov_key] = new_layer

        elif ov_type == "add_portal":
            # override_key = portal name, override_json = portal fields
            # Remove existing portal with same name first
            ws.portals = [p for p in ws.portals if p.name != ov_key]
            ws.portals.append(Portal.model_validate(ov_data))

        elif ov_type == "delete_portal":
            # override_key = portal name to delete
            ws.portals = [p for p in ws.portals if p.name != ov_key]

        elif ov_type == "location_parent":
            # override_key = location name, override_json = {"parent": "..."}
            new_parent = ov_data.get("parent", "")
            if new_parent:
                ws.location_parents[ov_key] = new_parent
            elif ov_key in ws.location_parents:
                del ws.location_parents[ov_key]

        elif ov_type == "location_tier":
            # override_key = location name, override_json = {"tier": "..."}
            new_tier = ov_data.get("tier", "")
            if new_tier:
                ws.location_tiers[ov_key] = new_tier

        else:
            logger.warning("Unknown override type: %s", ov_type)

    return ws


async def load_with_overrides(novel_id: str) -> WorldStructure:
    """Load WorldStructure with user overrides applied.

    Returns default structure if none exists.
    """
    from src.db import world_structure_override_store

    ws = await load(novel_id)
    if ws is None:
        ws = WorldStructure.create_default(novel_id)

    overrides = await world_structure_override_store.load_overrides(novel_id)
    if overrides:
        ws = _apply_overrides(ws, overrides)
        # save() 里的 _break_cycles 覆盖不到这条路径：override 是「读时」应用的，
        # _apply_overrides 的 location_parent 分支直接写 parent，不做环检查。
        # 成环后果不是死循环（_sort_by_hierarchy 有 visited 守卫），而是环内每个节点
        # 都有一个「在集合内」的父级 → roots 一个都不包含它们 → 这些地点在
        # 层级视图里整条消失，且无任何报错。
        broken = _break_cycles(ws.location_parents)
        if broken:
            logger.warning(
                "Broke %d cycle(s) after applying overrides for novel %s",
                broken, novel_id,
            )

    return ws
