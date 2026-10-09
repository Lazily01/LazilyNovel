"""Semantic retrieval cannot compare vectors from different model spaces."""
import hashlib
import os
import uuid
from types import SimpleNamespace

import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()


def test_space_fingerprint_normalizes_url_and_excludes_credentials():
    from src.services.embedding_service import _embedding_space_id

    first = SimpleNamespace(base_url="HTTPS://username:password@Embedding.Example:443/v1/?api_key=secret#fragment",
        model="same-model", api_key="key-one")
    second = SimpleNamespace(base_url="https://embedding.example/v1", model="same-model", api_key="key-two")
    assert _embedding_space_id(first, 1024) == _embedding_space_id(second, 1024)
    assert _embedding_space_id(first, 1024) != _embedding_space_id(second, 768)
    second.model = "different-model"
    assert _embedding_space_id(first, 1024) != _embedding_space_id(second, 1024)


def test_in_flight_vectors_keep_the_actual_requested_model_space(monkeypatch):
    from src.services import embedding_service

    replacement = SimpleNamespace(base_url="https://embedding.example/v1", model="model-b")

    class FirstModel:
        base_url = "https://embedding.example/v1"
        model = "model-a"

        def __call__(self, texts):
            current["fn"] = replacement
            return [[1.0] + [0.0] * 1023 for _ in texts]

    first = FirstModel()
    current = {"fn": first}
    monkeypatch.setattr(embedding_service, "_get_embed_fn", lambda: current["fn"])
    _, actual_space = embedding_service._embed_with_space(["actual request uses model A"])
    assert actual_space == embedding_service._embedding_space_id(first, 1024)
    assert actual_space != embedding_service._embedding_space_id(replacement, 1024)


@pytest.mark.asyncio
async def test_vector_rebuild_api_uses_owned_story_and_rejects_reversed_range(monkeypatch):
    from app.exceptions import BadRequest
    from app.routers.graph import reindex_vectors
    from src.services import embedding_service

    calls = []

    async def rebuild(novel_id, **kwargs):
        calls.append((novel_id, kwargs))
        return {"indexed_chapters": 2, "skipped_unverified_chapters": 1}

    monkeypatch.setattr(embedding_service, "rebuild_vectors_from_facts", rebuild)
    owned_story = SimpleNamespace(id=77)
    assert await reindex_vectors(story=owned_story, chapter_start=2, chapter_end=4) == {
        "indexed_chapters": 2, "skipped_unverified_chapters": 1,
    }
    assert calls == [("77", {"chapter_start": 2, "chapter_end": 4})]
    with pytest.raises(BadRequest):
        await reindex_vectors(story=owned_story, chapter_start=4, chapter_end=2)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.skipif(not os.environ.get("TEST_POSTGRES_URL"), reason="requires isolated Postgres + pgvector")
async def test_model_switch_rebuilds_vectors_without_text_extraction_and_handles_dimensions(monkeypatch):
    from sqlalchemy.engine import make_url
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterEmbedding, AnalyzerChapterFact, AnalyzerEntityEmbedding, AnalyzerNovel
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from src.db import database
    from src.services import embedding_service
    from src.services.entity_aggregator import chapter_facts

    url = make_url(os.environ["TEST_POSTGRES_URL"])
    assert url.database.startswith("lazilynovel_codex_audit_"), (
        "向量重建测试会清改向量数据，必须指向一次性库：TEST_POSTGRES_URL 的库名需以 "
        "lazilynovel_codex_audit_ 开头（CI 的库名见 .github/workflows/ci.yml 的 backend-pg）"
    )
    engine = create_async_engine(url.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False), poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(embedding_service, "async_session", maker)
    monkeypatch.setattr(database, "async_session", maker)
    monkeypatch.setattr(chapter_facts, "async_session", maker)

    class Model:
        base_url = "https://embedding.example/v1"

        def __init__(self, name, dimensions=1024):
            self.model = name
            self.dimensions = dimensions
            self.calls = 0

        def __call__(self, texts):
            self.calls += 1
            return [[1.0] + [0.0] * (self.dimensions - 1) for _ in texts]

    current = {"fn": Model("model-a")}
    monkeypatch.setattr(embedding_service, "_get_embed_fn", lambda: current["fn"])
    story_id = 1_100_000_000 + int(uuid.uuid4().hex[:6], 16)
    novel_id = str(story_id)
    body = "阿青正在站台检查列车时刻。"
    digest = hashlib.sha256(body.encode()).hexdigest()
    data = {"novel_id": novel_id, "chapter_id": 1, "source_digest": digest, "present_characters": ["阿青"],
        "characters": [{"name": "阿青", "appearance": "在站台工作", "appearance_frame": "current", "appearance_evidence": body}]}
    from src.models.chapter_fact import ChapterFact, FactSemanticReview
    from src.extraction.semantic_review import collect_claims
    verified = ChapterFact.model_validate({**data, "memory_contract_version": MEMORY_CONTRACT_VERSION, "source_review_complete": True})
    verified.semantic_reviews = [FactSemanticReview(claim_id=claim["id"],
        **{key: value for key, value in claim.items() if key != "id"}, verdict="supported") for claim in collect_claims(verified)]
    data = verified.model_dump()
    try:
        async with maker() as session:
            session.add(Story(id=story_id, title="独立向量模型切换测试"))
            await session.flush()
            session.add(AnalyzerNovel(id=novel_id, story_id=story_id, title="独立向量模型切换测试"))
            await session.flush()
            analyzer_chapter = AnalyzerChapter(novel_id=novel_id, chapter_num=1, title="车站", content=body)
            session.add(analyzer_chapter)
            session.add(Chapter(story_id=story_id, chapter_number=1, novel_content=f"<p>{body}</p>"))
            await session.flush()
            session.add(AnalyzerChapterFact(novel_id=novel_id, chapter_id=analyzer_chapter.id,
                fact_json=data, llm_model="do-not-reextract", is_truncated=False))
            await session.commit()

        await embedding_service.index_chapter(novel_id, 1, body, embedding_service.build_fact_summary(data))
        await embedding_service.index_entities_from_fact(novel_id, 1, data)
        assert len(await embedding_service.search_chapters(novel_id, "站台")) == 1
        assert len(await embedding_service.search_entities(novel_id, "阿青")) == 1
        current["fn"] = Model("model-b")  # same dimensions, different geometry
        assert await embedding_service.search_chapters(novel_id, "站台") == []
        assert await embedding_service.search_entities(novel_id, "阿青") == []

        async def forbidden_text_model(*args, **kwargs):
            raise AssertionError("向量重建不得重抽正文事实")

        from src.extraction.chapter_fact_extractor import extractor
        monkeypatch.setattr(extractor.ChapterFactExtractor, "extract", forbidden_text_model)
        result = await embedding_service.rebuild_vectors_from_facts(novel_id)
        assert result == {"indexed_chapters": 1, "skipped_unverified_chapters": 0}
        assert len(await embedding_service.search_chapters(novel_id, "站台")) == 1
        assert len(await embedding_service.search_entities(novel_id, "阿青")) == 1
        async with maker() as session:
            fact = (await session.execute(select(AnalyzerChapterFact).where(AnalyzerChapterFact.novel_id == novel_id))).scalar_one()
            assert fact.llm_model == "do-not-reextract" and fact.fact_json == data
            row = await session.get(AnalyzerChapterEmbedding, (novel_id, 1))
            model_b_space = row.embedding_space_id

        current["fn"] = Model("model-c", 768)
        assert await embedding_service.search_chapters(novel_id, "站台") == []
        assert await embedding_service.search_entities(novel_id, "阿青") == []
        with pytest.raises(embedding_service.EmbeddingDimensionError, match="不必重新提取正文事实"):
            await embedding_service.rebuild_vectors_from_facts(novel_id)
        async with maker() as session:
            row = await session.get(AnalyzerChapterEmbedding, (novel_id, 1))
            assert row.embedding_space_id == model_b_space
            row.embedding_space_id = None
            await session.commit()
        current["fn"] = Model("model-b")
        assert await embedding_service.search_chapters(novel_id, "站台") == []
        async with maker() as session:
            assert await session.get(AnalyzerChapterEmbedding, (novel_id, 1)) is not None
    finally:
        async with maker() as session:
            await session.execute(delete(AnalyzerEntityEmbedding).where(AnalyzerEntityEmbedding.novel_id == novel_id))
            await session.execute(delete(AnalyzerChapterEmbedding).where(AnalyzerChapterEmbedding.novel_id == novel_id))
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == novel_id))
            await session.execute(delete(Story).where(Story.id == story_id))
            await session.commit()
        await engine.dispose()
