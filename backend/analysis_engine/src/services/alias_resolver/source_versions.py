"""Validate alias caches across processes without loading paid fact bodies."""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select


async def alias_source_signature(novel_id: str, *, chapter_end: int | None = None,
                                  verified_only: bool = False) -> str:
    from shared.models.analyzer import (
        AnalyzerChapter, AnalyzerChapterFact, AnalyzerEntityDictionary,
        AnalyzerEntityOverride, AnalyzerNovel,
    )
    from shared.models.chapter import Chapter
    from src.db import database, main_app_bridge

    facts = select(
        AnalyzerChapterFact.id, AnalyzerChapterFact.extracted_at,
        AnalyzerChapterFact.fact_json["source_digest"].as_string(),
        AnalyzerChapterFact.fact_json["memory_contract_version"].as_integer(),
        AnalyzerChapterFact.fact_json["source_review_complete"].as_boolean(),
        AnalyzerChapterFact.is_truncated, AnalyzerChapter.chapter_num, AnalyzerChapter.is_excluded,
    ).join(AnalyzerChapter, (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
           & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id)).where(
        AnalyzerChapterFact.novel_id == novel_id)
    if chapter_end is not None:
        facts = facts.where(AnalyzerChapter.chapter_num <= chapter_end)
    facts = facts.order_by(AnalyzerChapter.chapter_num, AnalyzerChapterFact.id)

    # Main-app body writes always advance this model-owned version, including
    # when memory_facts and its in-process invalidation listeners were not loaded.
    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is not None:
        sources = select(Chapter.id, Chapter.chapter_number, Chapter.content_version,
                         Chapter.updated_at).where(Chapter.story_id == story_id)
        if chapter_end is not None:
            sources = sources.where(Chapter.chapter_number <= chapter_end)
        sources = sources.order_by(Chapter.chapter_number, Chapter.id)
    else:
        # ponytail: archived analyzer-only imports have no body version column.
        # Hash their selected text here until a persistent revision is available.
        sources = select(AnalyzerChapter.id, AnalyzerChapter.chapter_num,
                         AnalyzerChapter.content, AnalyzerChapter.is_excluded).where(
            AnalyzerChapter.novel_id == novel_id)
        if chapter_end is not None:
            sources = sources.where(AnalyzerChapter.chapter_num <= chapter_end)
        sources = sources.order_by(AnalyzerChapter.chapter_num, AnalyzerChapter.id)

    overrides = select(AnalyzerEntityOverride.id, AnalyzerEntityOverride.created_at,
                       AnalyzerEntityOverride.override_type, AnalyzerEntityOverride.override_key,
                       AnalyzerEntityOverride.override_json).where(
        AnalyzerEntityOverride.novel_id == novel_id).order_by(AnalyzerEntityOverride.id)
    payload = {"chapter_end": chapter_end, "verified_only": verified_only}
    async with database.async_session() as session:
        payload["facts"] = [tuple(row) for row in (await session.execute(facts)).all()]
        payload["sources"] = [tuple(row) for row in (await session.execute(sources)).all()]
        payload["overrides"] = [tuple(row) for row in (await session.execute(overrides)).all()]
        if chapter_end is None and not verified_only:
            dictionary = select(AnalyzerEntityDictionary.id, AnalyzerEntityDictionary.name,
                AnalyzerEntityDictionary.frequency, AnalyzerEntityDictionary.aliases,
                AnalyzerEntityDictionary.entity_type).where(
                AnalyzerEntityDictionary.novel_id == novel_id).order_by(AnalyzerEntityDictionary.id)
            payload["dictionary"] = [tuple(row) for row in (await session.execute(dictionary)).all()]
            payload["title"] = await session.scalar(select(AnalyzerNovel.title).where(AnalyzerNovel.id == novel_id))
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
