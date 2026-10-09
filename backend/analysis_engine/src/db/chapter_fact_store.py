"""CRUD operations for analyzer_chapter_facts table (ORM)."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import hashlib

from sqlalchemy import and_, case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import defer

from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
from shared.models.chapter import Chapter
from src.db import main_app_bridge
from src.db.database import async_session
from src.models.chapter_fact import ChapterFact


async def _lock_current_source(
    session, novel_id: str, chapter_id: int, expected_content: str,
) -> tuple[int, int | None] | None:
    """Lock the same source rows used by fact and scene writes."""
    source = (await session.execute(select(
        AnalyzerChapter.chapter_num, AnalyzerChapter.content, AnalyzerChapter.is_excluded,
    ).where(AnalyzerChapter.id == chapter_id, AnalyzerChapter.novel_id == novel_id)
        .with_for_update())).first()
    if not source or source.is_excluded or not expected_content.strip():
        return None
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        current_content = source.content or ""
    else:
        current_html = await session.scalar(select(Chapter.novel_content).where(
            Chapter.story_id == story_id, Chapter.chapter_number == source.chapter_num,
        ).with_for_update())
        current_content = main_app_bridge.html_to_plain(current_html)
    return (source.chapter_num, story_id) if current_content == expected_content else None


def _scene_fact_signature(fact: ChapterFact) -> str:
    """Bind refinement to the normalized facts actually shown to its model."""
    return hashlib.sha256(json.dumps(fact.model_dump(mode="json"), ensure_ascii=False,
        sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


async def insert_chapter_fact(
    novel_id: str,
    chapter_id: int,
    fact: ChapterFact,
    llm_model: str,
    extraction_ms: int,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    cost_cny: float = 0.0,
    is_truncated: bool = False,
    segment_count: int = 1,
    expected_content: str | None = None,
    expected_blueprint_version: int | None = None,
    expected_bible_signature: str | None = None,
    task_id: str | None = None,
    extraction_trace: dict | None = None,
    restoring: bool = False,
    restore_scenes: dict | None = None,
) -> bool:
    """Insert or replace facts; reject stale chapter or planning sources when supplied."""
    from src.services.foreshadowing_service import source_digest

    fact = fact.model_copy(update={"source_digest": fact.source_digest if restoring else source_digest(expected_content) if expected_content else ""})
    values = {
        "novel_id": novel_id,
        "chapter_id": chapter_id,
        "fact_json": fact.model_dump(),
        "llm_model": llm_model,
        "extraction_ms": extraction_ms,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": cost_usd,
        "cost_cny": cost_cny,
        "is_truncated": is_truncated,
        "segment_count": segment_count,
        "extraction_trace": extraction_trace,
    }
    if restoring:
        values["scenes_json"] = restore_scenes
    stmt = pg_insert(AnalyzerChapterFact).values(**values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[AnalyzerChapterFact.novel_id, AnalyzerChapterFact.chapter_id],
        set_={
            "fact_json": stmt.excluded.fact_json,
            "llm_model": stmt.excluded.llm_model,
            "extraction_ms": stmt.excluded.extraction_ms,
            "input_tokens": stmt.excluded.input_tokens,
            "output_tokens": stmt.excluded.output_tokens,
            "cost_usd": stmt.excluded.cost_usd,
            "cost_cny": stmt.excluded.cost_cny,
            "is_truncated": stmt.excluded.is_truncated,
            "segment_count": stmt.excluded.segment_count,
            "extraction_trace": stmt.excluded.extraction_trace,
            # Scene refinements describe a specific manuscript version. Keep
            # paid refinements only when both records prove the same source.
            "scenes_json": stmt.excluded.scenes_json if restoring else case(
                (and_(
                    AnalyzerChapterFact.fact_json["source_digest"].as_string() != "",
                    AnalyzerChapterFact.fact_json["source_digest"].as_string()
                    == stmt.excluded.fact_json["source_digest"].as_string(),
                ), AnalyzerChapterFact.scenes_json),
                else_=None,
            ),
            "extracted_at": func.now(),
        },
    )
    async with async_session() as session:
        if expected_blueprint_version is not None or expected_bible_signature is not None:
            if not await _planning_source_is_current(
                session, novel_id, expected_blueprint_version, expected_bible_signature,
            ):
                return False
        if expected_content is not None:
            source = await _lock_current_source(session, novel_id, chapter_id, expected_content)
            if source is None:
                return False
            chapter_num, story_id = source
            if story_id is not None and restoring:
                await session.execute(update(Chapter).where(
                    Chapter.story_id == story_id, Chapter.chapter_number == chapter_num,
                ).values(facts_content_hash=fact.source_digest or None, facts_task_id=None))
            if story_id is not None and task_id and not is_truncated and chapter_num > 0:
                # Save the same source identity as the fact in this transaction.
                # Reuse still requires this chapter's completed leaf status; the
                # ledger alone is never treated as successful extraction.
                await session.execute(
                    update(Chapter).where(
                        Chapter.story_id == story_id,
                        Chapter.chapter_number == chapter_num,
                    ).values(facts_content_hash=fact.source_digest, facts_task_id=task_id)
                )

        previous = await session.scalar(select(AnalyzerChapterFact).where(
            AnalyzerChapterFact.novel_id == novel_id, AnalyzerChapterFact.chapter_id == chapter_id,
        ).with_for_update())
        if previous is not None:
            from src.db.fact_revision_store import archive_snapshot
            snapshot = {column.name: getattr(previous, column.name) for column in AnalyzerChapterFact.__table__.columns}
            previous_digest = (previous.fact_json or {}).get("source_digest") or hashlib.sha256((expected_content or "").encode()).hexdigest()
            await archive_snapshot(session, novel_id, chapter_id, snapshot, previous_digest, task_id=task_id)
        await session.execute(stmt)
        await session.commit()
    return True


async def _planning_source_is_current(
    session, novel_id: str, blueprint_version: int | None, bible_signature: str | None,
) -> bool:
    """Lock the source rows until the fact upsert commits, including new Bible inserts.

    Locking Story FOR UPDATE also blocks a new analysis_results row's FK KEY SHARE
    lock in Postgres. Locking the latest source rows blocks in-place author edits.
    """
    from app.models.analysis_result import AnalysisResult
    from shared.models.story import Story

    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is None:
        return False
    parent = await session.scalar(
        select(Story.id).where(Story.id == story_id).with_for_update()
    )
    if parent is None:
        return False

    for analysis_type, expected in (
        ("story_blueprint", blueprint_version),
        ("story_bible", bible_signature),
    ):
        if expected is None:
            continue
        payload = await session.scalar(
            select(AnalysisResult.payload)
            .where(
                AnalysisResult.story_id == story_id,
                AnalysisResult.analysis_type == analysis_type,
            )
            .order_by(AnalysisResult.id.desc())
            .limit(1)
            .with_for_update()
        )
        try:
            source = json.loads(payload) if payload else {}
            if not isinstance(source, dict):
                return False
            current = (
                int(source.get("version") or 0)
                if analysis_type == "story_blueprint"
                else json.dumps(source, ensure_ascii=False, sort_keys=True)
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            return False
        if current != expected:
            return False
    return True


async def get_chapter_fact(novel_id: str, chapter_id: int) -> dict | None:
    """Retrieve a single chapter fact. Returns parsed dict or None."""
    async with async_session() as session:
        row = (
            await session.execute(
                select(
                    AnalyzerChapterFact.fact_json,
                    AnalyzerChapterFact.llm_model,
                    AnalyzerChapterFact.extracted_at,
                    AnalyzerChapterFact.extraction_ms,
                    AnalyzerChapterFact.input_tokens,
                    AnalyzerChapterFact.output_tokens,
                    AnalyzerChapterFact.cost_usd,
                    AnalyzerChapterFact.cost_cny,
                ).where(
                    AnalyzerChapterFact.novel_id == novel_id,
                    AnalyzerChapterFact.chapter_id == chapter_id,
                )
            )
        ).first()
        if row is None:
            return None
        d = dict(row._mapping)
        return {
            "fact": d["fact_json"],
            "llm_model": d["llm_model"],
            "extracted_at": d["extracted_at"],
            "extraction_ms": d["extraction_ms"],
            "input_tokens": d["input_tokens"] or 0,
            "output_tokens": d["output_tokens"] or 0,
            "cost_usd": d["cost_usd"] or 0.0,
            "cost_cny": d["cost_cny"] or 0.0,
        }


async def get_extraction_trace(novel_id: str, chapter_number: int) -> dict | None:
    async with async_session() as session:
        row = (await session.execute(select(
            AnalyzerChapterFact.extraction_trace, AnalyzerChapterFact.fact_json,
        ).join(AnalyzerChapter, (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
            & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id)).where(
            AnalyzerChapterFact.novel_id == novel_id,
            AnalyzerChapter.chapter_num == chapter_number,
        ))).first()
        if row is None or row.extraction_trace is None:
            return None
        return {"trace": row.extraction_trace,
                "source_digest": (row.fact_json or {}).get("source_digest", "")}


async def get_all_chapter_facts(novel_id: str) -> list[dict]:
    """Retrieve raw facts ordered by reader-facing chapter number.

    ``chapter_id`` remains the analyzer chapter's database primary key;
    ``chapter_number`` is its current reader-facing position.
    """
    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerChapterFact, AnalyzerChapter.chapter_num)
                .options(defer(AnalyzerChapterFact.extraction_trace))
                .join(
                    AnalyzerChapter,
                    (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                    & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
                )
                .where(AnalyzerChapterFact.novel_id == novel_id)
                .order_by(AnalyzerChapter.chapter_num)
            )
        ).all()
        out = []
        for f, chapter_number in rows:
            out.append(
                {
                    "chapter_id": f.chapter_id,
                    "chapter_number": chapter_number,
                    "fact": f.fact_json,
                    "llm_model": f.llm_model,
                    "extracted_at": f.extracted_at,
                    "extraction_ms": f.extraction_ms,
                    "input_tokens": f.input_tokens or 0,
                    "output_tokens": f.output_tokens or 0,
                    "cost_usd": f.cost_usd or 0.0,
                    "cost_cny": f.cost_cny or 0.0,
                    "is_truncated": bool(f.is_truncated) if f.is_truncated is not None else False,
                    "segment_count": f.segment_count or 1,
                }
            )
        return out


async def update_scenes(
    novel_id: str, chapter_id: int, scenes: list[dict],
    *, expected_source_digest: str | None = None,
    expected_fact_json: dict | None = None,
    expected_content: str | None = None,
) -> bool:
    """Store scenes, optionally only while their fact source is unchanged."""
    stmt = update(AnalyzerChapterFact).where(
        AnalyzerChapterFact.novel_id == novel_id,
        AnalyzerChapterFact.chapter_id == chapter_id,
    )
    if expected_source_digest is not None:
        stmt = stmt.where(
            AnalyzerChapterFact.fact_json["source_digest"].as_string()
            == expected_source_digest,
        )
    if expected_fact_json is not None:
        if (not isinstance(expected_fact_json, dict) or not expected_source_digest
                or expected_content is None
                or hashlib.sha256(expected_content.encode("utf-8")).hexdigest() != expected_source_digest):
            return False
        stmt = stmt.where(AnalyzerChapterFact.fact_json == expected_fact_json,
            AnalyzerChapterFact.is_truncated.is_(False))
    async with async_session() as session:
        fact_hash = None
        if expected_content is not None:
            source = await _lock_current_source(session, novel_id, chapter_id, expected_content)
            if source is None or source[0] <= 0:
                return False
            if expected_fact_json is not None:
                normalized = dict(expected_fact_json, chapter_id=source[0], novel_id=novel_id)
                try:
                    fact_hash = _scene_fact_signature(ChapterFact.model_validate(normalized))
                except ValueError:
                    return False
        result = await session.execute(stmt.values(scenes_json={
            "source_digest": expected_source_digest,
            "fact_hash": fact_hash,
            "scenes": scenes,
        }))
        await session.commit()
        return result.rowcount > 0


async def get_chapter_scenes(novel_id: str, chapter_id: int) -> list[dict] | None:
    """Return only scene refinements proven to describe the current manuscript."""
    async with async_session() as session:
        row = (
            await session.execute(
                select(AnalyzerChapter.chapter_num, AnalyzerChapterFact.scenes_json)
                .join(AnalyzerChapter,
                    (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                    & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id))
                .where(
                    AnalyzerChapterFact.novel_id == novel_id,
                    AnalyzerChapterFact.chapter_id == chapter_id,
                )
            )
        ).first()
    if row is None:
        return None
    chapter_number, stored = row
    if not isinstance(stored, dict) or not stored.get("source_digest"):
        return None
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_number, last_n=1)
    fact = next((fact for fact in facts if fact.chapter_id == chapter_number), None)
    return _scene_items_for_source(stored, fact.source_digest if fact else "",
        _scene_fact_signature(fact) if fact else "")


def _scene_items_for_source(stored, digest: str, fact_hash: str) -> list[dict] | None:
    # Legacy refinements have no independent source identity. Keep them in the
    # database for audit/recovery; callers use current-text rule fallback.
    if (not digest or not fact_hash or not isinstance(stored, dict)
            or stored.get("source_digest") != digest or stored.get("fact_hash") != fact_hash):
        return None
    scenes = stored.get("scenes")
    if not isinstance(scenes, list) or any(not isinstance(scene, dict) for scene in scenes):
        return None
    return scenes


async def get_all_scenes(novel_id: str) -> list[dict]:
    """Retrieve all scenes across all chapters for a novel.

    Returns a flat list of scene dicts, each augmented with ``chapter``
    (the reader-facing chapter_num, not the database primary key). Only
    chapters with current, source-verified ``scenes_json`` are included. The list is
    ordered by chapter_num, then by the scene's
    original index within the chapter.
    """
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

    source_versions = {fact.chapter_id: (fact.source_digest, _scene_fact_signature(fact))
                       for fact in await _load_chapter_facts(novel_id) if fact.chapter_id > 0}
    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerChapter.chapter_num, AnalyzerChapterFact.scenes_json)
                .join(
                    AnalyzerChapter,
                    (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                    & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
                )
                .where(
                    AnalyzerChapterFact.novel_id == novel_id,
                    AnalyzerChapterFact.scenes_json.is_not(None),
                )
                .order_by(AnalyzerChapter.chapter_num)
            )
        ).all()
        out: list[dict] = []
        for chapter_num, stored in rows:
            digest, fact_hash = source_versions.get(chapter_num, ("", ""))
            scenes = _scene_items_for_source(stored, digest, fact_hash)
            if scenes is None:
                continue
            for idx, scene in enumerate(scenes):
                scene_with_chapter = dict(scene)
                scene_with_chapter["chapter"] = chapter_num
                scene_with_chapter.setdefault("index", idx)
                out.append(scene_with_chapter)
        return out


async def delete_chapter_facts(
    novel_id: str, chapter_ids: list[int] | None = None
) -> None:
    """Delete chapter facts. If chapter_ids is None, delete all for the novel."""
    async with async_session() as session:
        if chapter_ids is None:
            await session.execute(
                delete(AnalyzerChapterFact).where(
                    AnalyzerChapterFact.novel_id == novel_id
                )
            )
        else:
            await session.execute(
                delete(AnalyzerChapterFact).where(
                    AnalyzerChapterFact.novel_id == novel_id,
                    AnalyzerChapterFact.chapter_id.in_(chapter_ids),
                )
            )
        await session.commit()
