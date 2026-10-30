"""章节事实加载（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import hashlib
import logging
from sqlalchemy import select

from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
from src.db.database import async_session
from src.models.chapter_fact import ChapterFact

logger = logging.getLogger(__name__)


def source_verified_characters(fact, body: str):
    """Paid leftover names need a literal source label or proved alias identity."""
    from src.extraction.semantic_review import identity_link_established
    from src.extraction.local_participants import display_local_name
    proven_names = {review.subject for review in fact.semantic_reviews or []
                    if review.kind == 'identity' and identity_link_established(review)}
    return [character for character in fact.characters
            if display_local_name(character.name) in body or character.name in proven_names]


# ── Load ChapterFacts ─────────────────────────────


async def _load_chapter_facts(
    novel_id: str,
    *,
    chapter_end: int | None = None,
    last_n: int | None = None,
    verified_only: bool = False,
) -> list[ChapterFact]:
    """Load ChapterFacts for a novel, ordered by chapter_num.

    - chapter_end：只取 chapter_num <= 该值的章（写前锚点/出场纪律用，
      未来章没有事实，长书全量加载是纯浪费）
    - last_n：只取最近 N 章（世界状态锚点用，防 1200 章全量膨胀），
      返回仍按章号升序。
    """
    stmt = (
        select(
            AnalyzerChapterFact.fact_json, AnalyzerChapter.chapter_num,
            AnalyzerChapterFact.is_truncated, AnalyzerChapter.is_excluded,
        )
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

    # 正文改动立即使旧抽取失效；不等下一次后台同步，也不混用两个正文版本。
    from src.services.foreshadowing_service import _load_source_texts

    texts = await _load_source_texts(novel_id, {row[1] for row in rows if row[1] > 0})

    facts: list[ChapterFact] = []
    for fact_json, chapter_num, is_truncated, is_excluded in rows:
        if is_truncated or (chapter_num > 0 and is_excluded):
            continue
        if not isinstance(fact_json, dict):
            logger.warning("Invalid stored chapter facts: novel=%s chapter=%s", novel_id, chapter_num)
            continue
        digest = fact_json.get("source_digest")
        if verified_only and chapter_num > 0 and not digest:
            continue
        if chapter_num > 0 and digest and (
            chapter_num not in texts
            or hashlib.sha256(texts[chapter_num].encode("utf-8")).hexdigest() != digest
        ):
            continue
        data = dict(fact_json)
        data["chapter_id"] = chapter_num
        data["novel_id"] = novel_id
        try:
            from src.extraction.semantic_review import project_semantic_fact, review_complete
            parsed = ChapterFact.model_validate(data)
            reviewed = review_complete(parsed)
            is_light = getattr(parsed, "review_mode", "full") == "light"
            if verified_only and chapter_num > 0 and not reviewed and not is_light:
                continue
            if parsed.memory_contract_version >= 4 and not reviewed and not is_light:
                parsed.source_review_complete = False
            # 轻量事实没有逐句复核，语义投影会按 not_reviewed 把字段全部剥掉；
            # 分层抽取的意义就是保留主抽取结果，所以轻量事实不做语义投影。
            projected = parsed if is_light else project_semantic_fact(parsed)
            if verified_only and chapter_num > 0:
                body = texts.get(chapter_num, "")
                # A rejected original candidate may remain in paid raw data.
                # Its name alone was never a reviewed claim; do not publish it
                # as a character profile merely because the chapter completed.
                projected.characters = source_verified_characters(projected, body)
            facts.append(projected)
        except ValueError:
            logger.warning("Invalid stored chapter facts: novel=%s chapter=%s", novel_id, chapter_num)
    return facts
