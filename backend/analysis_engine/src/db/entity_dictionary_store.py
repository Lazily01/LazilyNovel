"""CRUD operations for analyzer_entity_dictionary and analyzer_novels.prescan_status."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerEntityDictionary, AnalyzerNovel
from src.db.database import async_session
from src.models.entity_dict import EntityDictEntry


async def insert_batch(novel_id: str, entries: list[EntityDictEntry]) -> int:
    """Batch insert dictionary entries. Upsert on (novel_id, name) for dedup."""
    if not entries:
        return 0
    rows = [
        {
            "novel_id": novel_id,
            "name": e.name,
            "entity_type": e.entity_type,
            "frequency": e.frequency,
            "confidence": e.confidence,
            "aliases": e.aliases,
            "source": e.source,
            "sample_context": e.sample_context,
        }
        for e in entries
    ]
    stmt = pg_insert(AnalyzerEntityDictionary).values(rows)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_analyzer_entity_dict_novel_name",
        set_={
            "entity_type": stmt.excluded.entity_type,
            "frequency": stmt.excluded.frequency,
            "confidence": stmt.excluded.confidence,
            "aliases": stmt.excluded.aliases,
            "source": stmt.excluded.source,
            "sample_context": stmt.excluded.sample_context,
        },
    )
    async with async_session() as session:
        await session.execute(stmt)
        await session.commit()
    return len(entries)


def _entry_from_row(row) -> EntityDictEntry:
    d = dict(row._mapping)
    return EntityDictEntry(
        name=d["name"],
        entity_type=d["entity_type"] or "unknown",
        frequency=d["frequency"],
        confidence=d["confidence"],
        aliases=d["aliases"] or [],
        source=d["source"],
        sample_context=d["sample_context"],
    )


_ENTRY_COLS = (
    AnalyzerEntityDictionary.name,
    AnalyzerEntityDictionary.entity_type,
    AnalyzerEntityDictionary.frequency,
    AnalyzerEntityDictionary.confidence,
    AnalyzerEntityDictionary.aliases,
    AnalyzerEntityDictionary.source,
    AnalyzerEntityDictionary.sample_context,
)


async def get_all(novel_id: str) -> list[EntityDictEntry]:
    """Get all dictionary entries for a novel, ordered by frequency DESC."""
    async with async_session() as session:
        result = await session.execute(
            select(*_ENTRY_COLS)
            .where(AnalyzerEntityDictionary.novel_id == novel_id)
            .order_by(AnalyzerEntityDictionary.frequency.desc())
        )
        return [_entry_from_row(row) for row in result]


async def get_by_type(
    novel_id: str, entity_type: str, limit: int = 50
) -> list[EntityDictEntry]:
    """Get dictionary entries filtered by entity type."""
    async with async_session() as session:
        result = await session.execute(
            select(*_ENTRY_COLS)
            .where(
                AnalyzerEntityDictionary.novel_id == novel_id,
                AnalyzerEntityDictionary.entity_type == entity_type,
            )
            .order_by(AnalyzerEntityDictionary.frequency.desc())
            .limit(limit)
        )
        return [_entry_from_row(row) for row in result]


async def delete_all(novel_id: str) -> int:
    """Delete all dictionary entries for a novel. Returns deleted count."""
    async with async_session() as session:
        result = await session.execute(
            delete(AnalyzerEntityDictionary).where(
                AnalyzerEntityDictionary.novel_id == novel_id
            )
        )
        await session.commit()
        return result.rowcount


async def get_prescan_status(novel_id: str) -> str:
    """Get prescan status for a novel. Returns 'pending' if not found."""
    async with async_session() as session:
        novel = await session.get(AnalyzerNovel, novel_id)
        if novel is None:
            return "pending"
        return novel.prescan_status or "pending"


async def update_prescan_status(novel_id: str, status: str) -> None:
    """Update prescan status for a novel."""
    async with async_session() as session:
        await session.execute(
            update(AnalyzerNovel)
            .where(AnalyzerNovel.id == novel_id)
            .values(prescan_status=status, updated_at=func.now())
        )
        await session.commit()
