"""CRUD operations for analyzer_entity_overrides table.

Stores user-edited alias merges/splits as an override layer applied on top of
automatic alias resolution (see alias_resolver._apply_user_overrides). Mirrors
world_structure_override_store; the same (novel_id, type, key) UPSERT contract.

override_type semantics:
- "alias_merge": override_key = chosen canonical; override_json =
    {"members": [...all aliases incl. former canonicals...], "canonical": str,
     "auto_snapshot": {alias: auto_canonical_or_null}}  # snapshot optional
- "alias_split": override_key = source canonical; override_json =
    {"aliases": [...detached aliases...], "to": str | None,  # None => new entity
     "auto_snapshot": {alias: auto_canonical_or_null}}
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerEntityOverride
from src.db.database import async_session


_OVERRIDE_COLS = (
    AnalyzerEntityOverride.id,
    AnalyzerEntityOverride.override_type,
    AnalyzerEntityOverride.override_key,
    AnalyzerEntityOverride.override_json,
    AnalyzerEntityOverride.created_at,
)


async def save_override(
    novel_id: str,
    override_type: str,
    override_key: str,
    override_json: dict,
) -> int:
    """Insert or update an entity override. Returns the override id."""
    stmt = pg_insert(AnalyzerEntityOverride).values(
        novel_id=novel_id,
        override_type=override_type,
        override_key=override_key,
        override_json=override_json,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_analyzer_entity_overrides_novel_type_key",
        set_={
            "override_json": stmt.excluded.override_json,
            "created_at": func.now(),
        },
    ).returning(AnalyzerEntityOverride.id)
    async with async_session() as session:
        override_id = (await session.execute(stmt)).scalar_one()
        await session.commit()
    return override_id


async def load_overrides(novel_id: str) -> list[dict]:
    """Load all entity overrides for a novel, oldest first (apply order)."""
    async with async_session() as session:
        result = await session.execute(
            select(*_OVERRIDE_COLS)
            .where(AnalyzerEntityOverride.novel_id == novel_id)
            .order_by(AnalyzerEntityOverride.created_at, AnalyzerEntityOverride.id)
        )
        return [dict(row._mapping) for row in result]


async def delete_override(novel_id: str, override_id: int) -> bool:
    """Delete a specific override. Returns True if a row was deleted."""
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerEntityOverride).where(
                AnalyzerEntityOverride.id == override_id,
                AnalyzerEntityOverride.novel_id == novel_id,
            )
        )
        await session.commit()
        return result.rowcount > 0


async def delete_all_overrides(novel_id: str) -> int:
    """Delete all entity overrides for a novel. Returns count deleted."""
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerEntityOverride).where(
                AnalyzerEntityOverride.novel_id == novel_id
            )
        )
        await session.commit()
        return result.rowcount
