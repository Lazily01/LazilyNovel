"""Semantic summaries must match current prose, regardless of background sync timing."""
import hashlib
import os
import threading
import uuid

import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()


def test_embedding_refuses_partial_batch_instead_of_silently_dropping_entities(monkeypatch):
    from src.services import embedding_service

    monkeypatch.setattr(embedding_service, "_get_embed_fn", lambda: lambda texts: [[1.0]])
    with pytest.raises(RuntimeError, match="未写入部分索引"):
        embedding_service._embed_texts(["阿青", "老周"])


def test_fact_summary_distinguishes_present_from_merely_mentioned_characters():
    from src.services.embedding_service import build_fact_summary

    summary = build_fact_summary({
        "characters": [{"name": "阿青"}, {"name": "已故老师"}], "present_characters": ["阿青"],
    })
    assert "阿青在场" in summary
    assert "已故老师" not in summary
    assert "出场" not in build_fact_summary({"characters": [{"name": "已故老师"}]})


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.skipif(not os.environ.get("TEST_POSTGRES_URL"), reason="requires isolated Postgres + pgvector")
async def test_vectors_follow_source_version_exclusion_and_chapter_boundary(monkeypatch):
    import app.models  # Register related Chapter mappers for standalone runs.
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact, AnalyzerChapterEmbedding, AnalyzerEntityEmbedding, AnalyzerNovel
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from src.db import database
    from src.services import embedding_service
    from src.services.entity_aggregator import chapter_facts

    url = os.environ["TEST_POSTGRES_URL"]
    from sqlalchemy.engine import make_url
    assert make_url(url).database.startswith("lazilynovel_codex_audit_"), (
        "向量重建测试会清改向量数据，必须指向一次性库：TEST_POSTGRES_URL 的库名需以 "
        "lazilynovel_codex_audit_ 开头（CI 的库名见 .github/workflows/ci.yml 的 backend-pg）"
    )
    url = str(make_url(url).set(drivername="postgresql+asyncpg").render_as_string(hide_password=False))
    engine = create_async_engine(url, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(embedding_service, "async_session", maker)
    monkeypatch.setattr(database, "async_session", maker)
    monkeypatch.setattr(chapter_facts, "async_session", maker)
    main_thread = threading.get_ident()
    embedding_threads = []

    class FakeEmbedding:
        base_url = "https://embedding.test/v1"
        model = "source-freshness-model"

        def __call__(self, texts):
            embedding_threads.append(threading.get_ident())
            return [[1.0] + [0.0] * 1023 for _ in texts]

    monkeypatch.setattr(embedding_service, "_get_embed_fn", lambda: FakeEmbedding())
    story_id = 1_000_000_000 + int(uuid.uuid4().hex[:6], 16)
    novel_id = str(story_id)
    texts = {1: "阿青现在坐在站台。", 2: "没有版本来源的旧向量。", 3: "老周带阿青离开车站。",
                 4: "已经排除的章节。", 5: "阿青的伤已经包扎。"}
    try:
        async with maker() as session:
            session.add(Story(id=story_id, title="独立向量版本测试"))
            await session.flush()
            session.add(AnalyzerNovel(id=novel_id, story_id=story_id, title="独立向量版本测试"))
            await session.flush()
            for number, body in texts.items():
                session.add(Chapter(story_id=story_id, chapter_number=number, novel_content=f"<p>{body}</p>"))
                session.add(AnalyzerChapter(novel_id=novel_id, chapter_num=number,
                    title=f"第{number}章", content=body, is_excluded=False))
            await session.commit()
        for number, body in texts.items():
            await embedding_service.index_chapter(novel_id, number, body, "")
        async with maker() as session:
            row = await session.get(AnalyzerChapterEmbedding, (novel_id, 2))
            row.source_digest = None
            excluded = await session.scalar(select(AnalyzerChapter).where(
                AnalyzerChapter.novel_id == novel_id, AnalyzerChapter.chapter_num == 4))
            excluded.is_excluded = True
            await session.commit()

        hits = await embedding_service.search_chapters(novel_id, "站台", 10)
        assert {hit["chapter_num"] for hit in hits} == {1, 3, 5}
        bounded = await embedding_service.search_chapters(novel_id, "站台", 10, chapter_end=3)
        assert {hit["chapter_num"] for hit in bounded} == {1, 3}
        # 正文提交后、向量后台删除之前也不能召回旧摘要。
        async with maker() as session:
            chapter = (await session.execute(select(Chapter).where(
                Chapter.story_id == story_id, Chapter.chapter_number == 3,
            ))).scalar_one()
            chapter.novel_content = "<p>作者已把第三章改成医院场景。</p>"
            await session.commit()
        hits = await embedding_service.search_chapters(novel_id, "站台", 10)
        assert {hit["chapter_num"] for hit in hits} == {1, 5}

        for number in (1, 5):
            from src.models.chapter_fact import ChapterFact, FactSemanticReview
            from src.extraction.semantic_review import collect_claims
            fact = ChapterFact.model_validate({
                "novel_id": novel_id, "chapter_id": number, "memory_contract_version": MEMORY_CONTRACT_VERSION,
                "source_review_complete": True,
                "characters": [{"name": "阿青", "appearance": f"状态来自第{number}章"}],
                "source_digest": hashlib.sha256(texts[number].encode()).hexdigest(),
            })
            fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"],
                **{key: value for key, value in claim.items() if key != "id"}, verdict="supported") for claim in collect_claims(fact)]
            data = fact.model_dump()
            async with maker() as session:
                aid = await session.scalar(select(AnalyzerChapter.id).where(AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num == number))
                session.add(AnalyzerChapterFact(novel_id=novel_id, chapter_id=aid, fact_json=data,
                    llm_model="verified-fixture", is_truncated=False))
                await session.commit()
            await embedding_service.index_entities_from_fact(novel_id, number, data)
        # first_chapter仍为1，最新doc来自5，旧章对话不能借first_chapter过滤混入未来。
        assert await embedding_service.search_entities(novel_id, "阿青", 3, "person", chapter_end=3) == []
        entities = await embedding_service.search_entities(novel_id, "阿青", 3, "person")
        assert len(entities) == 1 and entities[0]["source_chapter"] == 5
        async with maker() as session:
            chapter = (await session.execute(select(Chapter).where(
                Chapter.story_id == story_id, Chapter.chapter_number == 5,
            ))).scalar_one()
            chapter.novel_content = "<p>作者改完第五章了。</p>"
            await session.commit()
        assert await embedding_service.search_entities(novel_id, "阿青", 3, "person") == []
        assert embedding_threads and all(ident != main_thread for ident in embedding_threads)
    finally:
        async with maker() as session:
            await session.execute(delete(AnalyzerEntityEmbedding).where(AnalyzerEntityEmbedding.novel_id == novel_id))
            await session.execute(delete(AnalyzerChapterEmbedding).where(AnalyzerChapterEmbedding.novel_id == novel_id))
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == novel_id))
            await session.execute(delete(Story).where(Story.id == story_id))
            await session.commit()
        await engine.dispose()
