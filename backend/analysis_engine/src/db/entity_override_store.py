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

from __future__ import annotations

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind, row_to_dict


async def save_override(
    novel_id: str,
    override_type: str,
    override_key: str,
    override_json: dict,
) -> int:
    """Insert or update an entity override. Returns the override id."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            jsonb_bind(
                """
                INSERT INTO analyzer_entity_overrides
                    (novel_id, override_type, override_key, override_json)
                VALUES (:novel_id, :override_type, :override_key, :override_json)
                ON CONFLICT(novel_id, override_type, override_key) DO UPDATE SET
                    override_json = EXCLUDED.override_json,
                    created_at = NOW()
                RETURNING id
                """,
                "override_json",
            ),
            {
                "novel_id": novel_id,
                "override_type": override_type,
                "override_key": override_key,
                "override_json": override_json,
            },
        )
        await conn.commit()
        return result.scalar_one()
    finally:
        await conn.close()


async def load_overrides(novel_id: str) -> list[dict]:
    """Load all entity overrides for a novel, oldest first (apply order)."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, override_type, override_key, override_json, created_at
                FROM analyzer_entity_overrides
                WHERE novel_id = :novel_id
                ORDER BY created_at, id
                """
            ),
            {"novel_id": novel_id},
        )
        return [row_to_dict(row) for row in result.fetchall()]
    finally:
        await conn.close()


async def delete_override(novel_id: str, override_id: int) -> bool:
    """Delete a specific override. Returns True if a row was deleted."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "DELETE FROM analyzer_entity_overrides "
                "WHERE id = :id AND novel_id = :novel_id"
            ),
            {"id": override_id, "novel_id": novel_id},
        )
        await conn.commit()
        return result.rowcount > 0
    finally:
        await conn.close()


async def delete_all_overrides(novel_id: str) -> int:
    """Delete all entity overrides for a novel. Returns count deleted."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text("DELETE FROM analyzer_entity_overrides WHERE novel_id = :novel_id"),
            {"novel_id": novel_id},
        )
        await conn.commit()
        return result.rowcount
    finally:
        await conn.close()
