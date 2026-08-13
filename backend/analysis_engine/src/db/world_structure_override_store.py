"""CRUD operations for analyzer_world_structure_overrides table."""

from __future__ import annotations

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind, row_to_dict


async def save_override(
    novel_id: str,
    override_type: str,
    override_key: str,
    override_json: dict,
) -> int:
    """Insert or update an override. Returns the override id."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            jsonb_bind(
                """
                INSERT INTO analyzer_world_structure_overrides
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
    """Load all overrides for a novel. Returns list of dicts with id, type, key, json."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT id, override_type, override_key, override_json, created_at
                FROM analyzer_world_structure_overrides
                WHERE novel_id = :novel_id
                ORDER BY created_at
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
                "DELETE FROM analyzer_world_structure_overrides "
                "WHERE id = :id AND novel_id = :novel_id"
            ),
            {"id": override_id, "novel_id": novel_id},
        )
        await conn.commit()
        return result.rowcount > 0
    finally:
        await conn.close()


async def delete_all_overrides(novel_id: str) -> int:
    """Delete all overrides for a novel. Returns count deleted."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "DELETE FROM analyzer_world_structure_overrides "
                "WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        await conn.commit()
        return result.rowcount
    finally:
        await conn.close()


async def get_overridden_keys(novel_id: str) -> set[tuple[str, str]]:
    """Return set of (override_type, override_key) for quick lookup."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                "SELECT override_type, override_key "
                "FROM analyzer_world_structure_overrides WHERE novel_id = :novel_id"
            ),
            {"novel_id": novel_id},
        )
        return {(row[0], row[1]) for row in result.fetchall()}
    finally:
        await conn.close()
