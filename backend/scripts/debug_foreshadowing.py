"""手动调豆包验证 foreshadowing 原始输出（诊断用）。"""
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
    print(f"第1章长度: {len(text1)}")

    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    from src.infra.llm_client import get_llm_client

    llm = get_llm_client()
    print("client:", type(llm).__name__, "model:", llm.model)
    ex = ChapterFactExtractor(llm=llm)
    example_text = ex._build_example_text()
    user_prompt = ex._build_user_prompt(1, text1[:3000], example_text)
    print("user prompt 含 foreshadowing 提醒:", "foreshadowing" in user_prompt)
    print("example 含 foreshadowing:", "foreshadowing" in example_text)

    result, usage = await llm.generate(
        system=ex.system_template.replace("{genre_context}", "").replace("{context}", "（无前序上下文）"),
        prompt=user_prompt,
        format=ex._schema,
        temperature=0.1,
        max_tokens=8192,
        timeout=300,
        num_ctx=None,
    )
    if isinstance(result, dict):
        fs = result.get("foreshadowing")
        print(f"原始输出 foreshadowing: {fs!r}")
        print(f"原始输出键: {sorted(result.keys())}")
    else:
        print(f"输出类型: {type(result).__name__} 前500字: {str(result)[:500]}")


asyncio.run(main())
