"""复刻分析任务的 extract() 完整路径验证伏笔（诊断用）。"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from app.core.database import SessionLocal
from sqlalchemy import text


async def main():
    with SessionLocal() as db:
        row = db.execute(text(
            "SELECT novel_content FROM chapters WHERE story_id=21 ORDER BY chapter_number LIMIT 1"
        )).fetchone()
    text1 = row[0]

    from src.extraction.chapter_fact_extractor import ChapterFactExtractor

    ex = ChapterFactExtractor()
    print("extractor examples 数:", len(ex.examples))
    print("example[0] 含 foreshadowing:", "foreshadowing" in ex.examples[0])
    print("example[3] 含 foreshadowing:", "foreshadowing" in ex.examples[3])

    fact, usage, meta = await ex.extract(
        novel_id="21",
        chapter_id=1,
        chapter_text=text1,
        context_summary="",
        genre_hint="realistic",
    )
    print(f"\nextract() 结果伏笔 {len(fact.foreshadowing)} 条:")
    for fs in fact.foreshadowing:
        print(f"  [{fs.status}] {fs.name}: {fs.content[:50]}")
    print(f"人物 {len(fact.characters)} 事件 {len(fact.events)} 概念 {len(fact.new_concepts)}")


asyncio.run(main())
