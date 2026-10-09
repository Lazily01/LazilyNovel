"""Context and raw fact reads keep source versions and chapter numbers distinct."""
from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session


@pytest.fixture
async def fact_storage(tmp_path, monkeypatch):
    import app.models  # noqa: F401
    from shared.database import Base
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact, AnalyzerNovel
    from src.db import chapter_fact_store, database
    from src.services.entity_aggregator import chapter_facts

    path = tmp_path / "context-facts.db"
    engine = create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(AnalyzerNovel(id="context-test", title="通用版本边界"))
        db.flush()
        # PKs intentionally run backwards, and JSON positions are all stale.
        for number, name in enumerate(("设定人物", "有效前章人物", "旧正文人物", "截断人物", "排除人物", "未来人物")):
            body = name + "正在行动。"
            chapter_id = 800 - number
            db.add(AnalyzerChapter(id=chapter_id, novel_id="context-test",
                chapter_num=number, title=str(number), content=body,
                is_excluded=number in (0, 4)))
            digest = hashlib.sha256(body.encode()).hexdigest()
            if number == 2:
                digest = hashlib.sha256("已经改写的旧正文".encode()).hexdigest()
            db.add(AnalyzerChapterFact(id=900 + number, novel_id="context-test",
                chapter_id=chapter_id, fact_json={"chapter_id": 1,
                    "novel_id": "context-test", "source_digest": digest if number else "",
                    "characters": [{"name": name}]},
                is_truncated=number == 3, llm_model="test"))
        db.commit()
    maker = async_sessionmaker(async_engine)
    monkeypatch.setattr(database, "async_session", maker)
    monkeypatch.setattr(chapter_fact_store, "async_session", maker)
    monkeypatch.setattr(chapter_facts, "async_session", maker)
    try:
        yield engine
    finally:
        await async_engine.dispose()
        engine.dispose()


async def test_context_uses_current_preceding_facts_and_keeps_first_chapter_seed(fact_storage):
    from src.extraction.context_summary_builder import ContextSummaryBuilder
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
    from shared.models.analyzer import AnalyzerChapterFact

    with Session(fact_storage) as db:
        row = db.get(AnalyzerChapterFact, 901)
        row.fact_json = {**row.fact_json, 'memory_contract_version': MEMORY_CONTRACT_VERSION,
            'source_review_complete': True, 'semantic_reviews': []}
        # A matching text fingerprint alone does not certify old model facts.
        unreviewed = db.get(AnalyzerChapterFact, 902)
        unreviewed.fact_json = {**unreviewed.fact_json,
            'source_digest': hashlib.sha256('旧正文人物正在行动。'.encode()).hexdigest()}
        db.commit()

    class Builder(ContextSummaryBuilder):
        async def _build_world_structure_section(self, _novel_id):
            return ""

        async def _build_dictionary_section(self, _novel_id):
            return ""

    builder = Builder()
    first = await builder.build("context-test", 1)
    assert "设定人物" in first
    assert "有效前章人物" not in first

    context = await builder.build("context-test", 5)
    assert "设定人物" in context and "有效前章人物" in context
    assert all(name not in context for name in ("旧正文人物", "截断人物", "排除人物", "未来人物"))


async def test_raw_fact_reader_preserves_pk_and_returns_current_chapter_order(fact_storage):
    from src.db import chapter_fact_store

    rows = await chapter_fact_store.get_all_chapter_facts("context-test")
    assert [row["chapter_number"] for row in rows] == list(range(6))
    assert [row["chapter_id"] for row in rows] == [800 - number for number in range(6)]
    assert rows[-1]["fact"]["chapter_id"] == 1  # raw JSON is not silently rewritten


async def test_scenes_update_rejects_mismatched_fact_source(fact_storage):
    from src.db import chapter_fact_store

    old_body = "有效前章人物正在行动。"
    digest = hashlib.sha256(old_body.encode()).hexdigest()
    old_scene = [{"summary": "原正文精修"}]
    snapshot = (await chapter_fact_store.get_chapter_fact("context-test", 799))["fact"]
    assert await chapter_fact_store.update_scenes("context-test", 799, old_scene,
        expected_source_digest=digest, expected_fact_json=snapshot, expected_content=old_body)
    assert not await chapter_fact_store.update_scenes("context-test", 799,
        [{"summary": "迟到的旧版本"}], expected_source_digest="wrong-version")
    assert await chapter_fact_store.get_chapter_scenes("context-test", 799) == old_scene


async def test_scene_reads_hide_unknown_or_edited_refinements_without_deleting_them(fact_storage):
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
    from src.db import chapter_fact_store

    digest = hashlib.sha256("有效前章人物正在行动。".encode()).hexdigest()
    scene = [{"summary": "精修场景"}]
    snapshot = (await chapter_fact_store.get_chapter_fact("context-test", 799))["fact"]
    assert await chapter_fact_store.update_scenes("context-test", 799, scene,
        expected_source_digest=digest, expected_fact_json=snapshot, expected_content="有效前章人物正在行动。")
    assert await chapter_fact_store.get_all_scenes("context-test") == [
        {"summary": "精修场景", "chapter": 1, "index": 0}]
    with Session(fact_storage) as db:
        db.get(AnalyzerChapter, 799).content = "作者已改写正文。"
        # This older paid refinement has no independently recorded source version.
        db.get(AnalyzerChapterFact, 905).scenes_json = [{"summary": "历史精修"}]
        db.commit()
    assert await chapter_fact_store.get_chapter_scenes("context-test", 799) is None
    assert await chapter_fact_store.get_chapter_scenes("context-test", 795) is None
    assert await chapter_fact_store.get_all_scenes("context-test") == []
    with Session(fact_storage) as db:
        assert db.get(AnalyzerChapterFact, 901).scenes_json["scenes"] == scene
        assert db.get(AnalyzerChapterFact, 905).scenes_json == [{"summary": "历史精修"}]


async def test_encyclopedia_and_legacy_qa_consume_current_source_facts(fact_storage, monkeypatch):
    from src.services import encyclopedia_service, query_service

    async def no_overrides(*_args):
        return {}, {}, set()

    async def empty_mapping(*_args):
        return {}

    async def empty_results(*_args, **_kwargs):
        return []

    async def no_profile(*_args, **_kwargs):
        raise ValueError("测试只核验逐章上下文")

    monkeypatch.setattr(encyclopedia_service, "_load_concept_overrides", no_overrides)
    stats = await encyclopedia_service.get_category_stats("context-test")
    assert stats["person"] == 3  # planning seed + two current chapters
    rows = await encyclopedia_service._load_facts_with_chapter_num("context-test")
    assert [row["fact"]["chapter_id"] for row in rows] == [0, 1, 5]

    prompts = []
    class LLM:
        async def generate_stream(self, **kwargs):
            prompts.append(kwargs)
            yield "模型自称还引用了[第999章]"

    monkeypatch.setattr(query_service, "get_llm_client", LLM)
    monkeypatch.setattr(query_service, "build_alias_map", empty_mapping)
    monkeypatch.setattr(query_service.entity_aggregator, "aggregate_person", no_profile)
    monkeypatch.setattr(query_service.embedding_service, "search_chapters", empty_results)
    monkeypatch.setattr(query_service.chapter_store, "search_chapters", empty_results)
    messages = [message async for message in query_service.query_stream(
        "context-test", "有效前章人物与旧正文人物有哪些信息？")]
    assert "有效前章人物" in prompts[0]["system"]
    assert "旧正文人物" not in prompts[0]["system"]
    assert "设定人物" not in prompts[0]["system"]
    assert "[第1章]" in prompts[0]["system"]
    assert messages[-1] == {"type": "done"}
    assert next(message for message in messages if message["type"] == "sources")["chapters"] == [1]


async def test_beat_check_rejects_stale_facts_and_matches_actual_chapter_number(fact_storage, monkeypatch):
    from src.api.routes import outline_routes
    from shared.models.analyzer import AnalyzerChapterFact

    async def novel(*_args):
        return {"title": "测试"}

    async def beats(*_args):
        return [{"chapter": 1, "goal": "动作"}, {"chapter": 2, "goal": "动作"}]

    calls = []
    class LLM:
        async def generate(self, **kwargs):
            calls.append(kwargs)
            return {"drifted": False, "reason": ""}, None

    monkeypatch.setattr(outline_routes, "_novel_or_404", novel)
    monkeypatch.setattr(outline_routes, "_kv_get", beats)
    monkeypatch.setattr(outline_routes, "get_llm_client", LLM)
    stale = await outline_routes.beat_check("context-test", 2)
    assert stale["checked"] is False and calls == []
    with Session(fact_storage) as db:
        row = db.get(AnalyzerChapterFact, 901)
        payload = dict(row.fact_json)
        payload["events"] = [{"summary": "实际正文事件", "type": "其他"}]
        row.fact_json = payload
        db.commit()
    current = await outline_routes.beat_check("context-test", 1)
    assert current["checked"] is True
    assert "实际正文事件" in calls[0]["prompt"]


async def test_current_stats_filter_stale_data_but_cost_audit_keeps_attempts(fact_storage, monkeypatch):
    import csv
    import io
    from types import SimpleNamespace
    from src.api.routes import analysis

    async def task(*_args):
        return {"status": "completed", "created_at": None, "updated_at": None}

    async def no_failed(*_args):
        return []

    async def novel(*_args):
        return {"title": "测试书"}

    monkeypatch.setattr(analysis.analysis_task_store, "get_latest_task", task)
    monkeypatch.setattr(analysis.analysis_task_store, "get_failed_chapters", no_failed)
    monkeypatch.setattr(analysis.novel_store, "get_novel", novel)
    monkeypatch.setattr(analysis, "get_analysis_service", lambda: SimpleNamespace(get_retry_progress=lambda _novel: None))
    latest = await analysis.get_latest_task("context-test")
    assert latest["stats"]["entities"] == 2
    assert latest["quality"]["truncated_chapters"] == 1  # historical attempt stays auditable
    detail = await analysis.get_cost_detail("context-test")
    assert detail["summary"]["total_chapters"] == 6
    assert [row["chapter_id"] for row in detail["chapters"]] == [800 - number for number in range(6)]
    assert [row["chapter_number"] for row in detail["chapters"]] == list(range(6))
    response = await analysis.export_cost_csv("context-test")
    assert "测试书" not in response.headers["content-disposition"]
    chunks = [chunk async for chunk in response.body_iterator]
    text = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in chunks)
    table = list(csv.reader(io.StringIO(text)))
    assert [row[0] for row in table[1:-1]] == [str(number) for number in range(6)]


async def test_legacy_qa_profile_does_not_present_planning_seed_as_written_fact(monkeypatch):
    from src.models.entity_profiles import AbilityEntry, AliasEntry, PersonProfile, RelationChain, RelationStage
    from src.services import query_service

    profile = PersonProfile(name="当前角色",
        aliases=[AliasEntry(name="规划昵称", first_chapter=0), AliasEntry(name="正文昵称", first_chapter=2)],
        abilities=[AbilityEntry(chapter=0, name="规划能力", dimension="能力", description=""),
            AbilityEntry(chapter=2, name="正文能力", dimension="能力", description="")],
        relations=[RelationChain(other_person="关系对象", stages=[
            RelationStage(chapters=[0], relation_type="仇人", evidences=["未写出的规划"]),
            RelationStage(chapters=[2], relation_type="朋友", evidences=["写出的关系"])]),
            RelationChain(other_person="仅规划角色", stages=[RelationStage(chapters=[0], relation_type="家人")])])

    async def aggregate(*_args, **_kwargs):
        return profile

    monkeypatch.setattr(query_service.entity_aggregator, "aggregate_person", aggregate)
    context, chapters = await query_service._build_profile_context("test", ["当前角色"])
    assert "正文昵称" in context and "正文能力" in context and "朋友" in context
    assert all(term not in context for term in ("规划昵称", "规划能力", "未写出的规划", "仅规划角色", "仇人", "第0章"))
    assert chapters == [2]


async def test_analysis_record_cost_range_uses_chapter_number_not_pk(fact_storage, monkeypatch):
    from shared.models.analyzer import AnalyzerAnalysisTask, AnalyzerChapterFact
    from src.api.routes import analysis
    from src.db import chapter_fact_store

    with Session(fact_storage) as db:
        db.add(AnalyzerAnalysisTask(id="range-audit", novel_id="context-test",
            status="completed", chapter_start=1, chapter_end=1))
        row = db.get(AnalyzerChapterFact, 901)
        row.input_tokens, row.output_tokens = 11, 7
        row.cost_usd, row.cost_cny = 0.12, 0.86
        db.commit()
    monkeypatch.setattr(analysis, "async_session", chapter_fact_store.async_session)
    result = await analysis.get_analysis_records()
    record = result["records"][0]
    assert record["chapter_count"] == 1
    assert (record["total_input_tokens"], record["total_output_tokens"]) == (11, 7)
    assert (record["total_cost_usd"], record["total_cost_cny"]) == (0.12, 0.86)
