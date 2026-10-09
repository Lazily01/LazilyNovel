"""Real source reader, condition runs and writing anchors share author corrections."""
import hashlib
import importlib
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401
from app.services import memory_facts
from app.services.conversation_tools.anchors import _build_writing_anchors
from app.services.scoped_memory_corrections import correction_key
from shared.database import Base
from shared.models.analyzer import AnalyzerNovel, AnalyzerChapter, AnalyzerChapterFact, AnalyzerEntityOverride
from shared.models.chapter import Chapter
from shared.models.story import Story
from src.models.chapter_fact import ChapterFact, CharacterFact, FactSemanticReview
from src.extraction.semantic_review import collect_claims, MEMORY_CONTRACT_VERSION


STORY = 974001


def digest(body):
    return hashlib.sha256(body.encode()).hexdigest()


@pytest.fixture
async def author_storage(tmp_path, monkeypatch):
    path = tmp_path / "author-condition.db"
    engine = create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    Base.metadata.create_all(engine)
    bodies = {1: "林青被困在门口。", 2: "林青仍然被困在门口。", 3: "林青已到未来港口。"}
    main_ids = {}
    with Session(engine) as session:
        session.add(Story(id=STORY, title="作者状态投影"))
        session.add(AnalyzerNovel(id=str(STORY), story_id=STORY, title="作者状态投影"))
        session.flush()
        for number, body in bodies.items():
            chapter = Chapter(story_id=STORY, chapter_number=number, novel_content=f"<p>{body}</p>")
            session.add(chapter)
            session.add(AnalyzerChapter(id=9100 + number, novel_id=str(STORY), chapter_num=number,
                content=body, title=str(number), is_excluded=False))
            session.flush()
            main_ids[number] = chapter.id
            state = "被困在门口" if number < 3 else "已到未来港口"
            fact = ChapterFact(novel_id=str(STORY), chapter_id=number, source_digest=digest(body),
                memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True,
                characters=[CharacterFact(name="林青", appearance=state, appearance_frame="current",
                    appearance_evidence=body, presence_frame="current", presence_evidence=body)],
                present_characters=["林青"])
            fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"],
                **{key: value for key, value in claim.items() if key != "id"}, verdict="supported", reason="fixture")
                for claim in collect_claims(fact)]
            session.add(AnalyzerChapterFact(id=9200 + number, novel_id=str(STORY), chapter_id=9100 + number,
                fact_json=fact.model_dump(mode="json"), llm_model="fixture"))
        session.commit()
    for name in ["src.db.database", "src.db.entity_override_store", "src.db.world_structure_store",
        "src.services.entity_aggregator.chapter_facts", "src.services.alias_resolver.merge",
        "src.services.alias_resolver.cleaning", "src.services.alias_resolver.overrides",
        "src.services.alias_resolver.source_versions", "src.services.entity_aggregator.person"]:
        importlib.import_module(name)
    sync_factory = sessionmaker(engine, expire_on_commit=False)
    async_factory = async_sessionmaker(async_engine, expire_on_commit=False)
    for name, module in list(sys.modules.items()):
        if not name.startswith(("src.", "app.", "shared.")) or module is None:
            continue
        if hasattr(module, "async_session"):
            monkeypatch.setattr(module, "async_session", async_factory)
        if hasattr(module, "SessionLocal"):
            monkeypatch.setattr(module, "SessionLocal", sync_factory)
    try:
        yield engine, bodies, main_ids
    finally:
        memory_facts._invalidate_story_memory_cache(STORY)
        await async_engine.dispose()
        engine.dispose()


def correction(engine, bodies, ids, number, value, *, row_id=1, scope="chapter", field="state"):
    payload = {"kind": "character", "entity_key": "林青", "scope": scope, "field": field,
        "operation": "replace", "corrected_text": value, "chapter_id": ids[number],
        "chapter_number": number, "source_digest": digest(bodies[number])}
    with Session(engine) as session:
        session.add(AnalyzerEntityOverride(id=row_id, novel_id=str(STORY), override_type="fact_correction",
            override_key=correction_key("character", "林青", scope, field, chapter_id=ids[number]), override_json=payload))
        session.commit()
    memory_facts._invalidate_story_memory_cache(STORY)


@pytest.mark.asyncio
async def test_source_bound_author_state_replaces_both_condition_and_actual_anchor(author_storage):
    engine, bodies, ids = author_storage
    correction(engine, bodies, ids, 1, "已离开门口")
    conditions = await memory_facts.get_character_conditions(STORY, chapter_end=1, verified_only=True)
    assert conditions == [{"name": "林青", "chapter": 1, "condition": "已离开门口"}]
    core, main = await _build_writing_anchors(STORY, "林青", "", "林青", chapter_number=2)
    assert "已离开门口" in main and "被困在门口" not in core + main
    with Session(engine) as session:
        raw = session.get(AnalyzerChapterFact, 9201).fact_json
        assert raw["characters"][0]["appearance"] == "被困在门口"
        chapter = session.get(Chapter, ids[1])
        chapter.novel_content = "<p>作者已经改写该章节。</p>"
        session.commit()
    assert await memory_facts.get_character_conditions(STORY, chapter_end=1, verified_only=True) == []
    _, edited_anchor = await _build_writing_anchors(STORY, "林青", "", "林青", chapter_number=2)
    assert "被困在门口" not in edited_anchor and "已离开门口" not in edited_anchor


@pytest.mark.asyncio
async def test_corrected_source_starts_its_own_run_without_future_or_profile_leak(author_storage):
    engine, bodies, ids = author_storage
    correction(engine, bodies, ids, 2, "已离开门口")
    correction(engine, bodies, ids, 3, "未来已被释放", row_id=2)
    correction(engine, bodies, ids, 1, "永远沿用林青这个名字", row_id=3, scope="story", field="profile")
    before = await memory_facts.get_character_conditions(STORY, chapter_end=1, verified_only=True)
    assert before == [{"name": "林青", "chapter": 1, "condition": "被困在门口"}]
    current = await memory_facts.get_character_conditions(STORY, chapter_end=2, verified_only=True)
    assert current == [{"name": "林青", "chapter": 2, "condition": "已离开门口"}]
    _, main = await _build_writing_anchors(STORY, "林青", "", "林青", chapter_number=3)
    assert "已离开门口" in main and "被困在门口" not in main and "未来已被释放" not in main
    assert "永远沿用林青这个名字" in main
