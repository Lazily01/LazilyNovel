"""章节事实加载（自 entity_aggregator 拆分）。"""
from __future__ import annotations

from sqlalchemy import text

from src.db.database import get_connection
from src.models.chapter_fact import ChapterFact


# ── Load ChapterFacts ─────────────────────────────


async def _load_chapter_facts(novel_id: str) -> list[ChapterFact]:
    """Load all ChapterFacts for a novel, ordered by chapter_num."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT cf.fact_json, c.chapter_num
                FROM analyzer_chapter_facts cf
                JOIN analyzer_chapters c ON cf.chapter_id = c.id AND cf.novel_id = c.novel_id
                WHERE cf.novel_id = :novel_id
                ORDER BY c.chapter_num
                """
            ),
            {"novel_id": novel_id},
        )
        facts: list[ChapterFact] = []
        for row in result.fetchall():
            data = dict(row[0])
            data["chapter_id"] = row[1]
            data["novel_id"] = novel_id
            facts.append(ChapterFact.model_validate(data))
        return facts
    finally:
        await conn.close()


