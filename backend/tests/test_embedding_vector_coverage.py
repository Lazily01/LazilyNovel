"""Coverage probes incur no model calls and preserve the latest entity snapshot."""
import hashlib
import os
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

pytestmark = [pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("TEST_POSTGRES_URL"), reason="isolated Postgres required")]


@pytest.mark.asyncio
async def test_current_coverage_is_free_and_old_rebuild_keeps_latest_entity(monkeypatch):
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
    for module in (embedding_service, chapter_facts, database):
        monkeypatch.setattr(module, "async_session", maker)

    class Model:
        base_url = "https://embedding.example/v1"
        model = "current-space"
        calls = 0

        def __call__(self, texts):
            self.calls += 1
            return [[1.0] + [0.0] * 1023 for _ in texts]

    model = Model()
    monkeypatch.setattr(embedding_service, "_get_embed_fn", lambda: model)
    story_id = 1_200_000_000 + int(uuid.uuid4().hex[:6], 16)
    novel_id = str(story_id)
    bodies = {1: "阿青受伤后在医院休息。", 2: "阿青已经康复，在车站工作。"}
    payloads = {}
    try:
        async with maker() as session:
            session.add(Story(id=story_id, title="独立向量覆盖核验"))
            await session.flush()
            session.add(AnalyzerNovel(id=novel_id, story_id=story_id, title="独立向量覆盖核验"))
            await session.flush()
            for number, body in bodies.items():
                data = {"novel_id": novel_id, "chapter_id": number, "source_digest": hashlib.sha256(body.encode()).hexdigest(),
                    "present_characters": ["阿青"], "characters": [{"name": "阿青", "appearance": body,
                    "appearance_frame": "current", "appearance_evidence": body}]}
                from src.models.chapter_fact import ChapterFact, FactSemanticReview
                from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, collect_claims
                fact = ChapterFact.model_validate({**data, 'memory_contract_version': MEMORY_CONTRACT_VERSION,
                    'source_review_complete': True})
                fact.semantic_reviews = [FactSemanticReview(claim_id=c['id'],
                    **{k:v for k,v in c.items() if k!='id'}, verdict='supported', support_evidence=body)
                    for c in collect_claims(fact)]
                data = fact.model_dump()
                payloads[number] = data
                ch = AnalyzerChapter(novel_id=novel_id, chapter_num=number, title=str(number), content=body)
                session.add(ch)
                session.add(Chapter(story_id=story_id, chapter_number=number, novel_content=f"<p>{body}</p>"))
                await session.flush()
                session.add(AnalyzerChapterFact(novel_id=novel_id, chapter_id=ch.id, fact_json=data, llm_model="no-reextract", is_truncated=False))
            await session.commit()

        await embedding_service.rebuild_vectors_from_facts(novel_id)
        calls = model.calls
        assert await embedding_service.vectors_cover_fact(novel_id, 1, payloads[1]["source_digest"], payloads[1])
        assert await embedding_service.vectors_cover_fact(novel_id, 2, payloads[2]["source_digest"], payloads[2])
        assert model.calls == calls
        # 已验证第二章为最新，因此单独重建第一章也只能使用第二章的实体描述。
        await embedding_service.rebuild_vectors_from_facts(novel_id, chapter_start=1, chapter_end=1)
        async with maker() as session:
            entity = await session.get(AnalyzerEntityEmbedding, (novel_id, "person_阿青"))
            assert entity.source_chapter == 2 and bodies[2] in entity.doc
        calls = model.calls
        await embedding_service.index_entities_from_fact(novel_id, 1, payloads[1])
        assert model.calls == calls  # 早章的旧实体不再付费嵌入，也不退回旧状态。
        assert await embedding_service.vectors_cover_fact(novel_id, 1, payloads[1]["source_digest"], payloads[1])
        assert model.calls == calls

        async with maker() as session:
            row = await session.get(AnalyzerChapterEmbedding, (novel_id, 1))
            row.embedding_space_id = None
            await session.commit()
        assert not await embedding_service.vectors_cover_fact(novel_id, 1, payloads[1]["source_digest"], payloads[1])
        assert model.calls == calls
        await embedding_service.rebuild_vectors_from_facts(novel_id, chapter_start=1, chapter_end=1)

        # 后章改稿移除人物后，旧source2不再合法；重建回当前最新有效source1。
        async with maker() as session:
            chapter = (await session.execute(select(Chapter).where(
                Chapter.story_id == story_id, Chapter.chapter_number == 2,
            ))).scalar_one()
            chapter.novel_content = "<p>作者重写后只有宁安出场。</p>"
            await session.commit()
        assert not await embedding_service.vectors_cover_fact(novel_id, 1, payloads[1]["source_digest"], payloads[1])
        await embedding_service.rebuild_vectors_from_facts(novel_id, chapter_start=1, chapter_end=1)
        async with maker() as session:
            entity = await session.get(AnalyzerEntityEmbedding, (novel_id, "person_阿青"))
            assert entity.source_chapter == 1 and bodies[1] in entity.doc
        calls = model.calls
        assert await embedding_service.vectors_cover_fact(novel_id, 1, payloads[1]["source_digest"], payloads[1])
        assert model.calls == calls
    finally:
        async with maker() as session:
            await session.execute(delete(AnalyzerEntityEmbedding).where(AnalyzerEntityEmbedding.novel_id == novel_id))
            await session.execute(delete(AnalyzerChapterEmbedding).where(AnalyzerChapterEmbedding.novel_id == novel_id))
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == novel_id))
            await session.execute(delete(Story).where(Story.id == story_id))
            await session.commit()
        await engine.dispose()
