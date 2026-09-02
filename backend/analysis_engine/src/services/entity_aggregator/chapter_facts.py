"""章节事实加载（自 entity_aggregator 拆分）。"""
from __future__ import annotations

from sqlalchemy import select

from app.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
from src.db.database import async_session
from src.models.chapter_fact import ChapterFact


# ── Load ChapterFacts ─────────────────────────────


async def _load_chapter_facts(novel_id: str) -> list[ChapterFact]:
    """Load all ChapterFacts for a novel, ordered by chapter_num."""
    stmt = (
        select(AnalyzerChapterFact.fact_json, AnalyzerChapter.chapter_num)
        .join(
            AnalyzerChapter,
            (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
            & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
        )
        .where(AnalyzerChapterFact.novel_id == novel_id)
        .order_by(AnalyzerChapter.chapter_num)
    )
    async with async_session() as session:
        rows = (await session.execute(stmt)).all()

    facts: list[ChapterFact] = []
    for fact_json, chapter_num in rows:
        data = dict(fact_json)
        data["chapter_id"] = chapter_num
        data["novel_id"] = novel_id
        facts.append(ChapterFact.model_validate(data))
    return facts
