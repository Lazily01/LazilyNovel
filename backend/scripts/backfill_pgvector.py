"""一次性向量重建：把已完成章节+实体重写进 pgvector（Chroma 退役后回填）。

只做 embedding（不跑 LLM 抽取）：读 chapters 正文 + analyzer_chapter_facts，
调 embedding_service.index_chapter / index_entities_from_fact。
用后即删。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "analysis_engine"))

from app.core.database import SessionLocal  # noqa: E402
from sqlalchemy import text  # noqa: E402

from src.services import embedding_service  # noqa: E402


async def main() -> None:
    with SessionLocal() as db:
        stories = db.execute(
            text("SELECT DISTINCT story_id FROM chapters ORDER BY story_id")
        ).fetchall()
        total = 0
        for (sid,) in stories:
            novel_id = str(sid)
            # facts.chapter_id 关联 analyzer_chapters.id（不是主应用 chapters.id），
            # 建立 chapter_num → analyzer_id 映射
            analyzer_ids = {
                r[1]: r[0]
                for r in db.execute(
                    text(
                        "SELECT id, chapter_num FROM analyzer_chapters WHERE novel_id=:n"
                    ),
                    {"n": novel_id},
                ).fetchall()
            }
            rows = db.execute(
                text(
                    "SELECT id, chapter_number, novel_content FROM chapters "
                    "WHERE story_id=:s AND length(novel_content) > 20 ORDER BY chapter_number"
                ),
                {"s": sid},
            ).fetchall()
            for cid, cnum, content in rows:
                from src.db.main_app_bridge import html_to_plain

                body = html_to_plain(content)
                # 事实摘要：从 analyzer_chapter_facts 读（有则用）
                fact_summary = ""
                a_id = analyzer_ids.get(cnum)
                if a_id is not None:
                    try:
                        from src.db.chapter_fact_store import get_chapter_fact

                        fact_row = await get_chapter_fact(novel_id, a_id)
                        if fact_row and fact_row.get("fact"):
                            fact = fact_row["fact"]
                            fact_summary = embedding_service.build_fact_summary(fact)
                            embedding_service.index_entities_from_fact(novel_id, cnum, fact)
                    except Exception as exc:
                        print(f"  fact failed for ch {cnum}: {exc}")
                try:
                    embedding_service.index_chapter(novel_id, cnum, body, fact_summary)
                    total += 1
                    print(f"  indexed story {sid} ch {cnum} ({len(body)}字)")
                except Exception as exc:
                    print(f"  index failed ch {cnum}: {exc}")
        print(f"done, {total} chapters indexed")

    # 验证：语义检索自测
    try:
        from src.db.chapter_fact_store import get_all_chapter_facts

        facts = await get_all_chapter_facts("69")
        print("facts for story69:", len(facts))
    except Exception:
        pass


asyncio.run(main())
