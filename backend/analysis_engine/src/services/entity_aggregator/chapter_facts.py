"""章节事实加载（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from sqlalchemy import select

from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
from src.db.database import async_session
from src.models.chapter_fact import ChapterFact


# ── Load ChapterFacts ─────────────────────────────


async def _load_chapter_facts(
    novel_id: str,
    *,
    chapter_end: int | None = None,
    last_n: int | None = None,
) -> list[ChapterFact]:
    """Load ChapterFacts for a novel, ordered by chapter_num.

    - chapter_end：只取 chapter_num <= 该值的章（写前锚点/出场纪律用，
      未来章没有事实，长书全量加载是纯浪费）
    - last_n：只取最近 N 章（世界状态锚点用，防 1200 章全量膨胀），
      返回仍按章号升序。
    """
    stmt = (
        select(AnalyzerChapterFact.fact_json, AnalyzerChapter.chapter_num)
        .join(
            AnalyzerChapter,
            (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
            & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
        )
        .where(AnalyzerChapterFact.novel_id == novel_id)
    )
    if chapter_end is not None:
        stmt = stmt.where(AnalyzerChapter.chapter_num <= chapter_end)
    if last_n is not None:
        stmt = stmt.order_by(AnalyzerChapter.chapter_num.desc()).limit(last_n)
    else:
        stmt = stmt.order_by(AnalyzerChapter.chapter_num)

    async with async_session() as session:
        rows = (await session.execute(stmt)).all()

    if last_n is not None:
        rows = list(reversed(rows))

    facts: list[ChapterFact] = []
    for fact_json, chapter_num in rows:
        data = dict(fact_json)
        data["chapter_id"] = chapter_num
        data["novel_id"] = novel_id
        facts.append(ChapterFact.model_validate(data))
    return facts
