"""CRUD operations for analyzer_chapter_facts table (ORM)."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
from shared.models.chapter import Chapter
from src.db import main_app_bridge
from src.db.database import async_session
from src.models.chapter_fact import ChapterFact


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
) -> bool:
    """Insert or replace facts; reject stale chapter or planning sources when supplied."""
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
    }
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
            source = (
                await session.execute(
                    select(
                        AnalyzerChapter.chapter_num,
                        AnalyzerChapter.content,
                        AnalyzerChapter.is_excluded,
                    )
                    .where(
                        AnalyzerChapter.id == chapter_id,
                        AnalyzerChapter.novel_id == novel_id,
                    )
                    .with_for_update()
                )
            ).first()
            if not source or source.is_excluded or not expected_content.strip():
                return False

            story_id = main_app_bridge.to_main_story_id(novel_id)
            if story_id is None:
                current_content = source.content or ""
            else:
                current_html = (
                    await session.execute(
                        select(Chapter.novel_content)
                        .where(
                            Chapter.story_id == story_id,
                            Chapter.chapter_number == source.chapter_num,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                current_content = main_app_bridge.html_to_plain(current_html)
            if current_content != expected_content:
                return False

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


async def get_all_chapter_facts(novel_id: str) -> list[dict]:
    """Retrieve all chapter facts for a novel, ordered by chapter_id."""
    async with async_session() as session:
        rows = (
            await session.execute(
                select(AnalyzerChapterFact)
                .where(AnalyzerChapterFact.novel_id == novel_id)
                .order_by(AnalyzerChapterFact.chapter_id)
            )
        ).scalars().all()
        out = []
        for f in rows:
            out.append(
                {
                    "chapter_id": f.chapter_id,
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
    novel_id: str, chapter_id: int, scenes: list[dict]
) -> None:
    """Store LLM-extracted scenes for a chapter."""
    async with async_session() as session:
        await session.execute(
            update(AnalyzerChapterFact)
            .where(
                AnalyzerChapterFact.novel_id == novel_id,
                AnalyzerChapterFact.chapter_id == chapter_id,
            )
            .values(scenes_json=scenes)
        )
        await session.commit()


async def get_chapter_scenes(novel_id: str, chapter_id: int) -> list[dict] | None:
    """Retrieve LLM-extracted scenes for a chapter. Returns list or None."""
    async with async_session() as session:
        scenes = (
            await session.execute(
                select(AnalyzerChapterFact.scenes_json).where(
                    AnalyzerChapterFact.novel_id == novel_id,
                    AnalyzerChapterFact.chapter_id == chapter_id,
                )
            )
        ).scalar_one_or_none()
        return scenes


async def get_all_scenes(novel_id: str) -> list[dict]:
    """Retrieve all scenes across all chapters for a novel.

    Returns a flat list of scene dicts, each augmented with ``chapter``
    (the reader-facing chapter_num, not the database primary key). Only
    chapters that have non-null ``scenes_json`` are included. The list is
    ordered by chapter_num, then by the scene's
    original index within the chapter.
    """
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
        for chapter_num, scenes in rows:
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
