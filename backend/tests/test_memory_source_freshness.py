"""Actual storage reads cannot revive edited, excluded or incomplete chapter facts."""
import hashlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session


@pytest.mark.asyncio
async def test_current_source_version_controls_fact_reads(tmp_path, monkeypatch):
    import app.models  # noqa: F401
    from app.services import memory_facts
    from shared.database import Base
    from shared.models.analyzer import AnalyzerNovel, AnalyzerChapter, AnalyzerChapterFact
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from src.services import foreshadowing_service
    from src.services.entity_aggregator import chapter_facts

    path = tmp_path / "source-versions.db"
    engine = create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Story(id=91001, title="版本边界"))
        db.add(AnalyzerNovel(id="91001", story_id=91001, title="版本边界"))
        db.flush()
        for number in range(8):
            body = f"人物在主叙事{number}行动。"
            if number:
                db.add(Chapter(story_id=91001, chapter_number=number, title=str(number), novel_content=f"<p>{body}</p>"))
            db.add(AnalyzerChapter(id=100 + number, novel_id="91001", chapter_num=number,
                title=str(number), content=body, is_excluded=number in (0, 4)))
            payload = {"characters": [{"name": f"人物{number}"}], "present_characters": [f"人物{number}"],
                "source_digest": hashlib.sha256(body.encode()).hexdigest() if number else ""}
            if number == 2:
                payload["source_digest"] = hashlib.sha256("旧正文".encode()).hexdigest()
            if number == 5:
                payload.pop("source_digest")  # legacy facts remain readable, but not verified
            db.add(AnalyzerChapterFact(id=200 + number, novel_id="91001", chapter_id=100 + number,
                fact_json=[] if number == 6 else payload, llm_model="test", is_truncated=number == 3))
        db.commit()
    maker = async_sessionmaker(async_engine)
    monkeypatch.setattr(chapter_facts, "async_session", maker)
    monkeypatch.setattr(foreshadowing_service, "async_session", maker, raising=False)
    # _load_source_texts imports this session at call time.
    from src.db import database
    monkeypatch.setattr(database, "async_session", maker)
    try:
        facts = await chapter_facts._load_chapter_facts("91001", chapter_end=3)
        assert [fact.chapter_id for fact in facts] == [0, 1]
        assert await memory_facts.get_explicit_chapter_presence(91001, 1) == {"人物1"}
        assert await memory_facts.get_explicit_chapter_presence(91001, 5) is None
        with Session(engine) as db:
            chapter = db.query(Chapter).filter_by(story_id=91001, chapter_number=1).one()
            chapter.novel_content = "<p>人物已经离开。</p>"
            db.commit()
        assert await memory_facts.get_explicit_chapter_presence(91001, 1) is None
        facts = await chapter_facts._load_chapter_facts("91001")
        assert [fact.chapter_id for fact in facts] == [0, 5, 7]
    finally:
        await async_engine.dispose()
        engine.dispose()


@pytest.mark.asyncio
async def test_verified_storage_cannot_publish_an_unsourced_candidate_name(tmp_path, monkeypatch):
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, collect_claims
    from src.models.chapter_fact import ChapterFact, FactSemanticReview
    from src.services.entity_aggregator import chapter_facts
    from src.services import foreshadowing_service
    from src.db import database
    from shared.database import Base
    from shared.models.story import Story
    from shared.models.chapter import Chapter
    from shared.models.analyzer import AnalyzerNovel, AnalyzerChapter, AnalyzerChapterFact
    import app.models  # noqa: F401

    body = "角色甲走进屋。司机站在门外。"
    fact = ChapterFact(novel_id="91002", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True, source_digest=hashlib.sha256(body.encode()).hexdigest(),
        present_characters=["角色甲"], characters=[{"name":"角色甲"},{"name":"张姓司机"}])
    fact.semantic_reviews = [FactSemanticReview(claim_id=c["id"],
        **{k:v for k,v in c.items()if k!="id"}, verdict="supported", support_evidence=body)
        for c in collect_claims(fact)]
    path = tmp_path / "phantom.db"
    engine = create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Story(id=91002,title="名字来源"));db.add(AnalyzerNovel(id="91002",title="名字来源"));db.flush()
        db.add(Chapter(story_id=91002,chapter_number=1,novel_content=body))
        db.add(AnalyzerChapter(id=901,novel_id="91002",chapter_num=1,title="1",content=body));db.flush()
        db.add(AnalyzerChapterFact(id=902,novel_id="91002",chapter_id=901,fact_json=fact.model_dump(),llm_model="fixture"));db.commit()
    maker=async_sessionmaker(async_engine)
    for module in (chapter_facts,foreshadowing_service,database):
        monkeypatch.setattr(module,"async_session",maker, raising=False)
    try:
        result = await chapter_facts._load_chapter_facts("91002",verified_only=True)
        assert [c.name for c in result[0].characters] == ["角色甲"]
        with Session(engine) as db:
            assert db.get(AnalyzerChapterFact,902).fact_json["characters"][1]["name"] == "张姓司机"
    finally:
        await async_engine.dispose();engine.dispose()
