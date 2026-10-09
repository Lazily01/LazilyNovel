"""Atomic fact backups and source-bound review-only retry candidates."""
from __future__ import annotations

import hashlib
import json
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFactRevision
from src.db.database import async_session


async def archive_snapshot(session, novel_id: str, chapter_id: int, snapshot: dict,
                           source_digest: str, *, kind: str = "backup", task_id: str | None = None) -> int:
    data = json.loads(json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str))
    fingerprint = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    stmt = pg_insert(AnalyzerChapterFactRevision).values(novel_id=novel_id, chapter_id=chapter_id,
        kind=kind, source_digest=source_digest, fingerprint=fingerprint, snapshot_json=data, origin_task_id=task_id)
    stmt = stmt.on_conflict_do_nothing(constraint="uq_analyzer_fact_revision_snapshot").returning(AnalyzerChapterFactRevision.id)
    revision_id = (await session.execute(stmt)).scalar_one_or_none()
    if revision_id is None:
        revision_id = await session.scalar(select(AnalyzerChapterFactRevision.id).where(
            AnalyzerChapterFactRevision.novel_id == novel_id, AnalyzerChapterFactRevision.chapter_id == chapter_id,
            AnalyzerChapterFactRevision.kind == kind, AnalyzerChapterFactRevision.fingerprint == fingerprint))
    return revision_id


async def save_candidate(novel_id: str, chapter_id: int, snapshot: dict, content: str, task_id: str) -> int | None:
    from src.db.chapter_fact_store import _lock_current_source
    async with async_session() as session:
        if await _lock_current_source(session, novel_id, chapter_id, content) is None:
            return None
        revision_id = await archive_snapshot(session, novel_id, chapter_id, snapshot,
            hashlib.sha256(content.encode()).hexdigest(), kind="candidate", task_id=task_id)
        await session.commit()
        return revision_id


async def get_candidate(novel_id: str, chapter_id: int, digest: str) -> dict | None:
    async with async_session() as session:
        row = await session.scalar(select(AnalyzerChapterFactRevision).where(
            AnalyzerChapterFactRevision.novel_id == novel_id, AnalyzerChapterFactRevision.chapter_id == chapter_id,
            AnalyzerChapterFactRevision.kind == "candidate", AnalyzerChapterFactRevision.source_digest == digest,
        ).order_by(AnalyzerChapterFactRevision.id.desc()).limit(1))
        return row.snapshot_json if row else None


async def list_revisions(novel_id: str, chapter_number: int) -> list[dict]:
    async with async_session() as session:
        rows = (await session.execute(select(AnalyzerChapterFactRevision.id,
            AnalyzerChapterFactRevision.kind, AnalyzerChapterFactRevision.source_digest,
            AnalyzerChapterFactRevision.origin_task_id, AnalyzerChapterFactRevision.created_at)
            .join(AnalyzerChapter, (AnalyzerChapterFactRevision.chapter_id == AnalyzerChapter.id)
                & (AnalyzerChapterFactRevision.novel_id == AnalyzerChapter.novel_id))
            .where(AnalyzerChapterFactRevision.novel_id == novel_id, AnalyzerChapter.chapter_num == chapter_number)
            .order_by(AnalyzerChapterFactRevision.id.desc()))).all()
        return [dict(row._mapping) for row in rows]


async def get_revision(novel_id: str, revision_id: int) -> dict | None:
    async with async_session() as session:
        row = (await session.execute(select(AnalyzerChapterFactRevision.snapshot_json,
            AnalyzerChapterFactRevision.chapter_id, AnalyzerChapterFactRevision.kind,
            AnalyzerChapterFactRevision.source_digest, AnalyzerChapter.chapter_num)
            .join(AnalyzerChapter, (AnalyzerChapterFactRevision.chapter_id == AnalyzerChapter.id)
                & (AnalyzerChapterFactRevision.novel_id == AnalyzerChapter.novel_id))
            .where(AnalyzerChapterFactRevision.novel_id == novel_id, AnalyzerChapterFactRevision.id == revision_id))).first()
        return dict(row._mapping) if row else None
