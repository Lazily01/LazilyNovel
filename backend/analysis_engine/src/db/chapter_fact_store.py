"""CRUD operations for analyzer_chapter_facts table."""

from sqlalchemy import text

from src.db.database import get_connection, jsonb_bind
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
) -> None:
    """Insert or replace a chapter fact record."""
    conn = await get_connection()
    try:
        await conn.execute(
            jsonb_bind(
                """
                INSERT INTO analyzer_chapter_facts
                    (novel_id, chapter_id, fact_json, llm_model, extraction_ms,
                     input_tokens, output_tokens, cost_usd, cost_cny,
                     is_truncated, segment_count)
                VALUES (:novel_id, :chapter_id, :fact_json, :llm_model, :extraction_ms,
                        :input_tokens, :output_tokens, :cost_usd, :cost_cny,
                        :is_truncated, :segment_count)
                ON CONFLICT(novel_id, chapter_id) DO UPDATE SET
                    fact_json = EXCLUDED.fact_json,
                    llm_model = EXCLUDED.llm_model,
                    extraction_ms = EXCLUDED.extraction_ms,
                    input_tokens = EXCLUDED.input_tokens,
                    output_tokens = EXCLUDED.output_tokens,
                    cost_usd = EXCLUDED.cost_usd,
                    cost_cny = EXCLUDED.cost_cny,
                    is_truncated = EXCLUDED.is_truncated,
                    segment_count = EXCLUDED.segment_count,
                    extracted_at = NOW()
                """,
                "fact_json",
            ),
            {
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
            },
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_chapter_fact(novel_id: str, chapter_id: int) -> dict | None:
    """Retrieve a single chapter fact. Returns parsed dict or None."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT fact_json, llm_model, extracted_at, extraction_ms,
                       input_tokens, output_tokens, cost_usd, cost_cny
                FROM analyzer_chapter_facts
                WHERE novel_id = :novel_id AND chapter_id = :chapter_id
                """
            ),
            {"novel_id": novel_id, "chapter_id": chapter_id},
        )
        row = result.fetchone()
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
    finally:
        await conn.close()


async def get_all_chapter_facts(novel_id: str) -> list[dict]:
    """Retrieve all chapter facts for a novel, ordered by chapter_id."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT chapter_id, fact_json, llm_model, extracted_at, extraction_ms,
                       input_tokens, output_tokens, cost_usd, cost_cny,
                       is_truncated, segment_count
                FROM analyzer_chapter_facts
                WHERE novel_id = :novel_id
                ORDER BY chapter_id
                """
            ),
            {"novel_id": novel_id},
        )
        out = []
        for row in result.fetchall():
            d = dict(row._mapping)
            out.append(
                {
                    "chapter_id": d["chapter_id"],
                    "fact": d["fact_json"],
                    "llm_model": d["llm_model"],
                    "extracted_at": d["extracted_at"],
                    "extraction_ms": d["extraction_ms"],
                    "input_tokens": d["input_tokens"] or 0,
                    "output_tokens": d["output_tokens"] or 0,
                    "cost_usd": d["cost_usd"] or 0.0,
                    "cost_cny": d["cost_cny"] or 0.0,
                    "is_truncated": bool(d["is_truncated"]) if d["is_truncated"] is not None else False,
                    "segment_count": d["segment_count"] or 1,
                }
            )
        return out
    finally:
        await conn.close()


async def update_scenes(
    novel_id: str, chapter_id: int, scenes: list[dict]
) -> None:
    """Store LLM-extracted scenes for a chapter."""
    conn = await get_connection()
    try:
        await conn.execute(
            jsonb_bind(
                """
                UPDATE analyzer_chapter_facts SET scenes_json = :scenes_json
                WHERE novel_id = :novel_id AND chapter_id = :chapter_id
                """,
                "scenes_json",
            ),
            {"scenes_json": scenes, "novel_id": novel_id, "chapter_id": chapter_id},
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_chapter_scenes(novel_id: str, chapter_id: int) -> list[dict] | None:
    """Retrieve LLM-extracted scenes for a chapter. Returns list or None."""
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT scenes_json FROM analyzer_chapter_facts
                WHERE novel_id = :novel_id AND chapter_id = :chapter_id
                """
            ),
            {"novel_id": novel_id, "chapter_id": chapter_id},
        )
        row = result.fetchone()
        if row is None or row[0] is None:
            return None
        return row[0]
    finally:
        await conn.close()


async def get_all_scenes(novel_id: str) -> list[dict]:
    """Retrieve all scenes across all chapters for a novel.

    Returns a flat list of scene dicts, each augmented with ``chapter``
    (the chapter_id).  Only chapters that have non-null ``scenes_json``
    are included.  The list is ordered by chapter_id, then by the scene's
    original index within the chapter.
    """
    conn = await get_connection()
    try:
        result = await conn.execute(
            text(
                """
                SELECT chapter_id, scenes_json FROM analyzer_chapter_facts
                WHERE novel_id = :novel_id AND scenes_json IS NOT NULL
                ORDER BY chapter_id
                """
            ),
            {"novel_id": novel_id},
        )
        out: list[dict] = []
        for row in result.fetchall():
            scenes = row[1]
            for idx, scene in enumerate(scenes):
                scene["chapter"] = row[0]
                scene.setdefault("index", idx)
                out.append(scene)
        return out
    finally:
        await conn.close()


async def delete_chapter_facts(
    novel_id: str, chapter_ids: list[int] | None = None
) -> None:
    """Delete chapter facts. If chapter_ids is None, delete all for the novel."""
    conn = await get_connection()
    try:
        if chapter_ids is None:
            await conn.execute(
                text("DELETE FROM analyzer_chapter_facts WHERE novel_id = :novel_id"),
                {"novel_id": novel_id},
            )
        else:
            ids = {f"cid{i}": cid for i, cid in enumerate(chapter_ids)}
            placeholders = ",".join(f":{k}" for k in ids)
            await conn.execute(
                text(
                    f"DELETE FROM analyzer_chapter_facts "
                    f"WHERE novel_id = :novel_id AND chapter_id IN ({placeholders})"
                ),
                {"novel_id": novel_id, **ids},
            )
        await conn.commit()
    finally:
        await conn.close()
