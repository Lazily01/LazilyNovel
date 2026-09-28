"""第 0 章设定种图必须在最终 upsert 时校验策划来源。"""
from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_source", ["bible", "bible_append", "blueprint"])
async def test_late_seed_cannot_replace_newer_setting_fact(tmp_path, monkeypatch, changed_source):
    """Author save lands while bootstrap is awaiting chapter setup; old seed must skip."""
    import app.models  # noqa: F401 register tables
    from app.models.analysis_result import AnalysisResult
    from app.services.story_bootstrap import _bible_signature
    from shared.database import Base
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact, AnalyzerNovel
    from shared.models.story import Story
    from src.db import chapter_fact_store
    from src.services import graph_seed

    db_path = tmp_path / "seed-source.db"
    sync_engine = create_engine(f"sqlite:///{db_path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    story_id = 80101
    novel_id = str(story_id)
    old_bible = {"protagonist": {"name": "旧角色"}}
    with Session(sync_engine) as db:
        db.add(Story(id=story_id, title="种图并发书"))
        db.add(AnalysisResult(
            story_id=story_id, analysis_type="story_bible",
            payload=json.dumps(old_bible, ensure_ascii=False), findings_count=0,
        ))
        db.add(AnalysisResult(
            story_id=story_id, analysis_type="story_blueprint",
            payload='{"version": 1, "premise": "旧规划"}', findings_count=0,
        ))
        db.add(AnalyzerNovel(id=novel_id, story_id=story_id, title="种图并发书"))
        db.add(AnalyzerChapter(id=1, novel_id=novel_id, chapter_num=0, title="设定", is_excluded=True))
        db.add(AnalyzerChapterFact(
            id=1, novel_id=novel_id, chapter_id=1,
            fact_json={"characters": [{"name": "作者新角色"}]}, llm_model="new-seed",
        ))
        db.commit()

    async def fake_ensure_novel(_novel_id):
        return None

    entered = asyncio.Event()
    release = asyncio.Event()

    async def paused_chapter(_novel_id):
        entered.set()
        await release.wait()
        return 1

    monkeypatch.setattr(graph_seed, "ensure_novel_row", fake_ensure_novel)
    monkeypatch.setattr(graph_seed, "_ensure_setting_chapter_row", paused_chapter)
    monkeypatch.setattr(chapter_fact_store, "async_session", async_sessionmaker(async_engine))
    monkeypatch.setattr(graph_seed, "insert_chapter_fact", chapter_fact_store.insert_chapter_fact)

    try:
        async with async_sessionmaker(async_engine)() as db:
            assert await chapter_fact_store._planning_source_is_current(
                db, novel_id, 1, _bible_signature(old_bible),
            )
        task = asyncio.create_task(graph_seed.seed_bible_to_graph(
            novel_id, old_bible, expected_blueprint_version=1,
            expected_bible_signature=_bible_signature(old_bible),
        ))
        await asyncio.wait_for(entered.wait(), timeout=2)
        with Session(sync_engine) as db:
            if changed_source == "bible_append":
                db.add(AnalysisResult(
                    story_id=story_id, analysis_type="story_bible",
                    payload='{"protagonist": {"name": "作者新角色"}}', findings_count=0,
                ))
            else:
                row = db.scalar(select(AnalysisResult).where(
                    AnalysisResult.story_id == story_id,
                    AnalysisResult.analysis_type == (
                        "story_bible" if changed_source == "bible" else "story_blueprint"
                    ),
                ))
                row.payload = (
                    '{"protagonist": {"name": "作者新角色"}}'
                    if changed_source == "bible" else '{"version": 2, "premise": "作者新规划"}'
                )
            db.commit()
        release.set()
        assert await task is False
        with Session(sync_engine) as db:
            fact = db.scalar(select(AnalyzerChapterFact).where(
                AnalyzerChapterFact.novel_id == novel_id, AnalyzerChapterFact.chapter_id == 1,
            ))
            assert fact.fact_json["characters"][0]["name"] == "作者新角色"
            assert fact.llm_model == "new-seed"
    finally:
        release.set()
        await async_engine.dispose()
        sync_engine.dispose()
