"""CRUD operations for analyzer_world_structure_overrides table."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerWorldStructureOverride
from src.db.database import async_session


_OVERRIDE_COLS = (
    AnalyzerWorldStructureOverride.id,
    AnalyzerWorldStructureOverride.override_type,
    AnalyzerWorldStructureOverride.override_key,
    AnalyzerWorldStructureOverride.override_json,
    AnalyzerWorldStructureOverride.created_at,
)


async def save_override(
    novel_id: str,
    override_type: str,
    override_key: str,
    override_json: dict,
) -> int:
    """Insert or update an override. Returns the override id."""
    stmt = pg_insert(AnalyzerWorldStructureOverride).values(
        novel_id=novel_id,
        override_type=override_type,
        override_key=override_key,
        override_json=override_json,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_analyzer_ws_overrides_novel_type_key",
        set_={
            "override_json": stmt.excluded.override_json,
            "created_at": func.now(),
        },
    ).returning(AnalyzerWorldStructureOverride.id)
    async with async_session() as session:
        override_id = (await session.execute(stmt)).scalar_one()
        await session.commit()
    return override_id


async def load_overrides(novel_id: str) -> list[dict]:
    """Load all overrides for a novel. Returns list of dicts with id, type, key, json."""
    async with async_session() as session:
        result = await session.execute(
            select(*_OVERRIDE_COLS)
            .where(AnalyzerWorldStructureOverride.novel_id == novel_id)
            .order_by(AnalyzerWorldStructureOverride.created_at)
        )
        return [dict(row._mapping) for row in result]


async def delete_override(novel_id: str, override_id: int) -> bool:
    """Delete a specific override. Returns True if a row was deleted."""
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerWorldStructureOverride).where(
                AnalyzerWorldStructureOverride.id == override_id,
                AnalyzerWorldStructureOverride.novel_id == novel_id,
            )
        )
        await session.commit()
        return result.rowcount > 0


async def delete_all_overrides(novel_id: str) -> int:
    """Delete all overrides for a novel. Returns count deleted."""
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerWorldStructureOverride).where(
                AnalyzerWorldStructureOverride.novel_id == novel_id
            )
        )
        await session.commit()
        return result.rowcount


async def get_overridden_keys(novel_id: str) -> set[tuple[str, str]]:
    """Return set of (override_type, override_key) for quick lookup."""
    async with async_session() as session:
        result = await session.execute(
            select(
                AnalyzerWorldStructureOverride.override_type,
                AnalyzerWorldStructureOverride.override_key,
            ).where(AnalyzerWorldStructureOverride.novel_id == novel_id)
        )
        return {(row[0], row[1]) for row in result}
