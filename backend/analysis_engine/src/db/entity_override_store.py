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
import hashlib
from sqlalchemy import delete, func, or_, select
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
    *,
    expected_source: tuple[int, int, str] | None = None,
    supersedes_id: int | None = None,
) -> int:
    """Insert or update an entity override. Returns the override id."""
    async with async_session() as session:
        if expected_source is not None:
            from shared.models.chapter import Chapter
            from src.db.main_app_bridge import html_to_plain

            story_id, chapter_id, digest = expected_source
            if novel_id != str(story_id):
                raise ValueError("章节不属于该作品")
            source = (await session.execute(select(Chapter.novel_content).where(
                Chapter.id == chapter_id, Chapter.story_id == story_id,
            ).with_for_update())).first()
            if not source or hashlib.sha256(html_to_plain(source.novel_content).encode()).hexdigest() != digest:
                raise ValueError("本章正文已改变，请重新打开勘误后再保存")
        wanted = [AnalyzerEntityOverride.override_key == override_key]
        if supersedes_id is not None:
            wanted.append(AnalyzerEntityOverride.id == supersedes_id)
        # Consistent row order for scope changes and undo avoids opposing locks.
        locked = list((await session.scalars(select(AnalyzerEntityOverride).where(
            AnalyzerEntityOverride.novel_id == novel_id,
            AnalyzerEntityOverride.override_type == override_type,
            or_(*wanted),
        ).order_by(AnalyzerEntityOverride.id).with_for_update())).all())
        existing = next((row for row in locked if row.override_key == override_key), None)
        if existing and (existing.override_json or {}).get("superseded_by"):
            raise ValueError("这条勘误已被新的范围替代，请刷新后编辑")
        payload = dict(override_json)
        if existing and (existing.override_json or {}).get("supersedes_id"):
            payload["supersedes_id"] = existing.override_json["supersedes_id"]
        replaced = None
        if supersedes_id is not None:
            replaced = next((row for row in locked if row.id == supersedes_id), None)
            if not replaced or (replaced.override_json or {}).get("superseded_by"):
                raise ValueError("原勘误已改变，请刷新后再调整范围")
            if replaced.override_key == override_key:
                replaced = None
            else:
                payload["supersedes_id"] = replaced.id
        stmt = pg_insert(AnalyzerEntityOverride).values(
            novel_id=novel_id, override_type=override_type,
            override_key=override_key, override_json=payload,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_analyzer_entity_overrides_novel_type_key",
            set_={"override_json": stmt.excluded.override_json, "created_at": func.now()},
        ).returning(AnalyzerEntityOverride.id)
        override_id = (await session.execute(stmt)).scalar_one()
        if replaced is not None:
            replaced.override_json = {**(replaced.override_json or {}), "superseded_by": override_id}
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
        initial = (await session.execute(select(AnalyzerEntityOverride.override_json).where(
            AnalyzerEntityOverride.id == override_id, AnalyzerEntityOverride.novel_id == novel_id,
        ))).first()
        if initial is None:
            return False
        previous_id = (initial.override_json or {}).get("supersedes_id")
        ids = [override_id] + ([previous_id] if type(previous_id) is int else [])
        locked = list((await session.scalars(select(AnalyzerEntityOverride).where(
            AnalyzerEntityOverride.novel_id == novel_id, AnalyzerEntityOverride.id.in_(ids),
        ).order_by(AnalyzerEntityOverride.id).with_for_update())).all())
        row = next((item for item in locked if item.id == override_id), None)
        if row is None or (row.override_json or {}).get("superseded_by"):
            return False
        if (row.override_json or {}).get("supersedes_id") != previous_id:
            raise ValueError("勘误范围已改变，请刷新后重试")
        if previous_id:
            previous = next((item for item in locked if item.id == previous_id and item.override_type == row.override_type), None)
            if previous and (previous.override_json or {}).get("superseded_by") == override_id:
                previous.override_json = {k: v for k, v in previous.override_json.items() if k != "superseded_by"}
        await session.delete(row)
        await session.commit()
        return True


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
