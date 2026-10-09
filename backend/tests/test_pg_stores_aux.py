"""PG 集成测试：辅助 store 层（会话/实体词典/实体覆写/埋点/世界结构/WS覆写）ORM 化后的往返契约。

默认跳过（integration + TEST_POSTGRES_URL）。fixture 只做幂等 upgrade head，
不重置 schema；测试用随机 novel_id 自清理。
"""
from __future__ import annotations

import os
import uuid

import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
from sqlalchemy import delete

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("TEST_POSTGRES_URL"),
        reason="TEST_POSTGRES_URL 未设置：需要真实 Postgres（含 pgvector）",
    ),
]


@pytest.mark.asyncio
async def test_scoped_correction_source_guard_and_reversible_scope_change(pg_schema):
    import hashlib
    from sqlalchemy import select
    from shared.models.story import Story
    from shared.models.chapter import Chapter
    from shared.models.analyzer import AnalyzerNovel
    from src.db.database import async_session
    from src.db import entity_override_store

    async with async_session() as session:
        story = Story(title="QA勘误事务", plots="")
        session.add(story)
        await session.flush()
        sid = story.id
        chapter = Chapter(story_id=sid, chapter_number=3, title="原文", novel_content="<p>角色甲握紧杯子。</p>")
        session.add(chapter)
        session.add(AnalyzerNovel(id=str(sid), title="QA勘误事务", total_chapters=3))
        await session.flush()
        cid = chapter.id
        await session.commit()
    nid = str(sid)
    digest = hashlib.sha256("角色甲握紧杯子。".encode()).hexdigest()
    try:
        legacy_id = await entity_override_store.save_override(nid, "fact_correction", "char:角色甲",
            {"kind": "character", "corrected_text": "作者原有文本"})
        payload = {"kind": "character", "entity_key": "角色甲", "scope": "chapter", "field": "state",
                   "corrected_text": "本章已平复", "chapter_id": cid, "source_digest": digest}
        with pytest.raises(ValueError, match="正文已改变"):
            await entity_override_store.save_override(nid, "fact_correction", "chapter:changed", payload,
                expected_source=(sid, cid, "b" * 64), supersedes_id=legacy_id)
        rows = await entity_override_store.load_overrides(nid)
        assert len(rows) == 1 and "superseded_by" not in rows[0]["override_json"]
        scoped_id = await entity_override_store.save_override(nid, "fact_correction", "chapter:current", payload,
            expected_source=(sid, cid, digest), supersedes_id=legacy_id)
        rows = {r["id"]: r for r in await entity_override_store.load_overrides(nid)}
        assert rows[legacy_id]["override_json"]["corrected_text"] == "作者原有文本"
        assert rows[legacy_id]["override_json"]["superseded_by"] == scoped_id
        assert rows[scoped_id]["override_json"]["supersedes_id"] == legacy_id
        assert await entity_override_store.delete_override(nid, legacy_id) is False
        with pytest.raises(ValueError, match="范围替代"):
            await entity_override_store.save_override(nid, "fact_correction", "char:角色甲",
                {"kind": "character", "corrected_text": "过时客户端文本"})
        assert await entity_override_store.delete_override(nid, scoped_id) is True
        rows = await entity_override_store.load_overrides(nid)
        assert len(rows) == 1 and "superseded_by" not in rows[0]["override_json"]
        async with async_session() as session:
            assert await session.scalar(select(Chapter.novel_content).where(Chapter.id == cid)) == "<p>角色甲握紧杯子。</p>"
    finally:
        async with async_session() as session:
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == nid))
            await session.execute(delete(Story).where(Story.id == sid))
            await session.commit()

TEST_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


@pytest.mark.asyncio
async def test_capability_upgrade_recovers_paid_pre_fold_original_from_postgres(pg_schema):
    import hashlib
    from types import SimpleNamespace
    from sqlalchemy import delete, select
    from shared.models.story import Story
    from shared.models.chapter import Chapter
    from shared.models.analyzer import AnalyzerNovel, AnalyzerChapter, AnalyzerChapterFact
    from src.db.database import async_session
    from src.models.chapter_fact import ChapterFact
    from src.services.analysis_service.pipeline import PipelineMixin

    body = "门边守卫和楼梯口男人不是同一个人。"
    sha = hashlib.sha256(body.encode()).hexdigest()
    ctx = hashlib.sha256("独立前章上下文".encode()).hexdigest()
    async with async_session() as session:
        story = Story(title="QA原付费输入恢复", plots="")
        session.add(story)
        await session.flush()
        sid, nid = story.id, str(story.id)
        session.add(Chapter(story_id=sid, chapter_number=1, title="原稿", novel_content=f"<p>{body}</p>"))
        session.add(AnalyzerNovel(id=nid, story_id=sid, title="QA原付费输入恢复"))
        await session.flush()
        chapter = AnalyzerChapter(novel_id=nid, chapter_num=1, content=body, title="原稿", analysis_status="pending")
        session.add(chapter)
        await session.flush()
        aid = chapter.id
        original = ChapterFact(novel_id=nid, chapter_id=1, source_digest=sha,
            characters=[{"name": "门边守卫"}, {"name": "楼梯口男人"}]).model_dump(mode="json")
        old = {**original, "memory_contract_version": MEMORY_CONTRACT_VERSION - 1,
            "characters": [{"name": "门边守卫", "new_aliases": ["楼梯口男人"]}]}
        session.add(AnalyzerChapterFact(novel_id=nid, chapter_id=aid, fact_json=old, llm_model="already-paid",
            extraction_trace={"source_sha256": sha, "context_digest": ctx,
                "stages": [{"stage": "source_grounding.input", "data": original}]}))
        await session.commit()
    async def context(*_args, **_kwargs):
        return "独立前章上下文"
    async def forbidden(**_kwargs):
        raise AssertionError("原付费输入完整且同源同上下文，升级不能重付主生成")
    service = PipelineMixin()
    service.context_builder = SimpleNamespace(build=context)
    service.extractor = SimpleNamespace(extract=forbidden)
    try:
        _, restored, usage, _ = await service._prefetch_extract(nid, 1, body, None, None,
            chapter_meta={"id": aid, "analysis_status": "pending", "error_type": None})
        assert [c.name for c in restored.characters] == ["门边守卫", "楼梯口男人"]
        assert usage.total_tokens == 0
        async with async_session() as session:
            persisted = await session.scalar(select(AnalyzerChapterFact).where(AnalyzerChapterFact.chapter_id == aid))
            assert len(persisted.fact_json["characters"]) == 1
    finally:
        async with async_session() as session:
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == nid))
            await session.execute(delete(Story).where(Story.id == sid))
            await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("old_body", ["旧正文。", ""])
async def test_cleanup_source_lock_keeps_new_paid_fact_and_creates_no_false_backup(pg_schema, old_body):
    from shared.models.story import Story
    from shared.models.chapter import Chapter
    from shared.models.analyzer import AnalyzerNovel, AnalyzerChapter
    from src.db.database import async_session
    from src.db import chapter_store, chapter_fact_store, fact_revision_store
    from src.models.chapter_fact import ChapterFact

    current = "最新正文已经抽取。"
    async with async_session() as session:
        story = Story(title="QA旧清理不能删新事实", plots="")
        session.add(story)
        await session.flush()
        sid = story.id
        nid = str(sid)
        session.add(Chapter(story_id=sid, chapter_number=1, title="当前源", novel_content=f"<p>{current}</p>"))
        session.add(AnalyzerNovel(id=nid, title=story.title, total_chapters=1))
        await session.flush()
        chapter = AnalyzerChapter(novel_id=nid, chapter_num=1, title="当前源", content=current)
        session.add(chapter)
        await session.flush()
        aid = chapter.id
        await session.commit()
    try:
        fact = ChapterFact(novel_id=nid, chapter_id=1, characters=[{"name": "宁安"}])
        assert await chapter_fact_store.insert_chapter_fact(nid, aid, fact, "paid-current", 2,
            input_tokens=42, expected_content=current)
        before = await chapter_fact_store.get_chapter_fact(nid, aid)
        with pytest.raises(ValueError, match="正文在旧记忆清理前已经变化"):
            await chapter_store.delete_chapter_facts(nid, [1], expected_content=old_body)
        assert await chapter_fact_store.get_chapter_fact(nid, aid) == before
        assert await fact_revision_store.list_revisions(nid, 1) == []
        assert await chapter_store.delete_chapter_facts(nid, [1], expected_content=current) == 1
        assert len(await fact_revision_store.list_revisions(nid, 1)) == 1
    finally:
        async with async_session() as session:
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == nid))
            await session.execute(delete(Story).where(Story.id == sid))
            await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("unversioned", [False, True])
@pytest.mark.parametrize("archive_fails", [False, True])
async def test_clearing_paid_facts_archives_complete_record_or_rolls_back(novel_id, monkeypatch, unversioned, archive_fails):
    import hashlib
    from shared.models.analyzer import AnalyzerChapter
    from src.db.database import async_session
    from src.db import chapter_store, chapter_fact_store, fact_revision_store
    from src.models.chapter_fact import ChapterFact

    body = "宁安看着窗外。"
    async with async_session() as session:
        chapter = AnalyzerChapter(novel_id=novel_id, chapter_num=1, title="清理保护", content=body)
        session.add(chapter)
        await session.flush()
        cid = chapter.id
        await session.commit()
    fact = ChapterFact(novel_id=novel_id, chapter_id=1, characters=[{"name": "宁安"}])
    assert await chapter_fact_store.insert_chapter_fact(novel_id, cid, fact, "paid-original", 5,
        input_tokens=31, output_tokens=7, cost_cny=0.29,
        expected_content=None if unversioned else body, extraction_trace={"paid": True})
    original = await chapter_fact_store.get_chapter_fact(novel_id, cid)
    if archive_fails:
        async def failed_archive(*_args, **_kwargs):
            raise RuntimeError("backup write failure")

        monkeypatch.setattr(fact_revision_store, "archive_snapshot", failed_archive)
        with pytest.raises(RuntimeError, match="backup write failure"):
            await chapter_store.delete_chapter_facts(novel_id, [1])
        assert await chapter_fact_store.get_chapter_fact(novel_id, cid) == original
        assert await fact_revision_store.list_revisions(novel_id, 1) == []
        return
    assert await chapter_store.delete_chapter_facts(novel_id, [1]) == 1
    assert await chapter_fact_store.get_chapter_fact(novel_id, cid) is None
    history = await fact_revision_store.list_revisions(novel_id, 1)
    assert len(history) == 1
    assert history[0]["source_digest"] == ("" if unversioned else hashlib.sha256(body.encode()).hexdigest())
    backup = (await fact_revision_store.get_revision(novel_id, history[0]["id"]))["snapshot_json"]
    assert backup["fact_json"] == original["fact"]
    assert backup["input_tokens"] == 31 and backup["output_tokens"] == 7
    assert backup["cost_cny"] == 0.29 and backup["extraction_trace"] == {"paid": True}


@pytest.mark.asyncio
async def test_force_upgrade_pending_transition_still_reuses_paid_candidate(pg_schema):
    import hashlib
    from types import SimpleNamespace
    from shared.models.story import Story
    from shared.models.chapter import Chapter
    from shared.models.analyzer import AnalyzerNovel, AnalyzerChapter
    from src.db.database import async_session
    from src.db import chapter_store, fact_revision_store, analysis_task_store
    from src.models.chapter_fact import ChapterFact
    from src.services.analysis_service.pipeline import PipelineMixin

    body, context = "宁安在门口等候。", "不变的前序上下文"
    async with async_session() as session:
        story = Story(title="QA候选重试状态转换", plots="")
        session.add(story)
        await session.flush()
        sid = story.id
        nid = str(sid)
        session.add(Chapter(story_id=sid, chapter_number=1, title="原文", novel_content=f"<p>{body}</p>"))
        session.add(AnalyzerNovel(id=nid, title=story.title, total_chapters=1))
        await session.flush()
        chapter = AnalyzerChapter(novel_id=nid, chapter_num=1, title="原文", content=body,
            analysis_status="failed", error_type="semantic_review")
        session.add(chapter)
        await session.flush()
        aid = chapter.id
        await session.commit()
    try:
        digest = hashlib.sha256(body.encode()).hexdigest()
        snapshot = {"fact_json": ChapterFact(novel_id=nid, chapter_id=1, source_digest=digest,
            memory_contract_version=3).model_dump(), "context_digest": hashlib.sha256(context.encode()).hexdigest(),
            "input_tokens": 321, "output_tokens": 42}
        await fact_revision_store.save_candidate(nid, aid, snapshot, body, "failed-paid-job")
        assert await analysis_task_store.create_task_if_idle(f"force-{nid}", nid, 1, 1, force=True) is None
        metadata = await chapter_store.get_chapter_content(nid, 1)
        assert metadata["analysis_status"] == "pending" and metadata["error_type"] == "semantic_review"

        async def build(*_args, **_kwargs):
            return context

        async def forbid_primary(**_kwargs):
            raise AssertionError("强制任务的 pending 转换不能导致第二次付费主提取")

        pipeline = PipelineMixin()
        pipeline.context_builder = SimpleNamespace(build=build)
        pipeline.extractor = SimpleNamespace(extract=forbid_primary)
        result = await pipeline._prefetch_extract(nid, 1, body, None, None, chapter_meta=metadata)
        assert result[1].source_digest == digest and result[2].total_tokens == 0
    finally:
        async with async_session() as session:
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == nid))
            await session.execute(delete(Story).where(Story.id == sid))
            await session.commit()


@pytest.mark.asyncio
async def test_paid_fact_backup_restore_and_failed_candidate_preserve_old_active_result(pg_schema, monkeypatch):
    import hashlib
    from sqlalchemy import select
    from shared.models.story import Story
    from shared.models.chapter import Chapter
    from shared.models.analyzer import AnalyzerNovel, AnalyzerChapter
    from src.db.database import async_session
    from src.db import chapter_fact_store, fact_revision_store
    from src.models.chapter_fact import ChapterFact
    from app.services import memory_upgrade
    body = "宁安握着钥匙。"
    digest = hashlib.sha256(body.encode()).hexdigest()
    async with async_session() as session:
        story = Story(title="QA付费记忆恢复", plots="")
        session.add(story); await session.flush()
        sid = story.id; nid = str(sid)
        main_chapter = Chapter(story_id=sid, chapter_number=3, title="第3章", novel_content=f"<p>{body}</p>")
        session.add(main_chapter)
        session.add(AnalyzerNovel(id=nid, title="QA付费记忆恢复", total_chapters=3)); await session.flush()
        analyzer_chapter = AnalyzerChapter(novel_id=nid, chapter_num=3, title="第3章", content=body)
        session.add(analyzer_chapter); await session.flush()
        aid, cid = analyzer_chapter.id, main_chapter.id
        await session.commit()
    try:
        old = ChapterFact(novel_id=nid, chapter_id=3, characters=[{"name": "宁安", "appearance": "原有付费摘要"}])
        assert await chapter_fact_store.insert_chapter_fact(nid, aid, old, "paid-old", 5,
            input_tokens=321, output_tokens=42, cost_cny=0.37, expected_content=body)
        new = ChapterFact(novel_id=nid, chapter_id=3, characters=[{"name": "宁安", "appearance": "后来结果"}])
        assert await chapter_fact_store.insert_chapter_fact(nid, aid, new, "paid-new", 7, expected_content=body)
        history = await fact_revision_store.list_revisions(nid, 3)
        assert len(history) == 1 and history[0]["kind"] == "backup"
        revision = await fact_revision_store.get_revision(nid, history[0]["id"])
        assert revision["snapshot_json"]["input_tokens"] == 321
        assert revision["snapshot_json"]["fact_json"]["characters"][0]["appearance"] == "原有付费摘要"
        pending = new.model_copy(update={"source_digest": digest, "memory_contract_version": 2, "semantic_reviews": None})
        candidate_id = await fact_revision_store.save_candidate(nid, aid, {"fact_json": pending.model_dump(),
            "context_digest": "unchanged-predecessor"}, body, "candidate-task")
        assert candidate_id is not None
        assert (await chapter_fact_store.get_chapter_fact(nid, aid))["fact"]["characters"][0]["appearance"] == "后来结果"
        assert (await fact_revision_store.get_candidate(nid, aid, digest))["context_digest"] == "unchanged-predecessor"
        monkeypatch.setattr(memory_upgrade, "_chapter_sources", lambda _sid: [{"chapter_id": cid,
            "chapter_number": 3, "source_digest": digest, "content": body}])
        result = await memory_upgrade.restore_revision(sid, history[0]["id"])
        assert result["provider_calls"] == 0
        restored = await chapter_fact_store.get_chapter_fact(nid, aid)
        assert restored["fact"]["characters"][0]["appearance"] == "原有付费摘要"
        assert restored["input_tokens"] == 321 and restored["cost_cny"] == 0.37
        assert len(await fact_revision_store.list_revisions(nid, 3)) == 3
        with pytest.raises(ValueError, match="候选"):
            await memory_upgrade.restore_revision(sid, candidate_id)
        async with async_session() as session:
            assert await session.scalar(select(Chapter.novel_content).where(Chapter.id == cid)) == f"<p>{body}</p>"
        current = ChapterFact(novel_id=nid, chapter_id=3, source_digest=digest,
            memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True, semantic_reviews=[])
        assert await chapter_fact_store.insert_chapter_fact(nid, aid, current, "verified-old", 0, expected_content=body)
        async with async_session() as session:
            chapter = await session.get(AnalyzerChapter, aid)
            chapter.analysis_status = "failed"
            chapter.error_type = "semantic_review"
            await session.commit()
        plan = await memory_upgrade.upgrade_plan(sid)
        assert plan["upgrade_count"] == 1
        assert plan["chapters"][0]["status"] == "review_pending"
        assert (await chapter_fact_store.get_chapter_fact(nid, aid))["fact"]["semantic_reviews"] == []
        monkeypatch.setattr(memory_upgrade, "_chapter_sources", lambda _sid: [{"chapter_id": cid,
            "chapter_number": 3, "source_digest": "b" * 64, "content": "正文改过"}])
        with pytest.raises(ValueError, match="正文已改变"):
            await memory_upgrade.restore_revision(sid, history[0]["id"])
    finally:
        async with async_session() as session:
            await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == nid))
            await session.execute(delete(Story).where(Story.id == sid))
            await session.commit()


@pytest.fixture(scope="module")
def pg_schema():
    """幂等 upgrade head + 各 store 的 async_session 重绑到测试库。"""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from pg_helpers import bind_test_sessions, upgrade_head

    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.db import (
        conversation_store,
        entity_dictionary_store,
        entity_override_store,
        chapter_fact_store,
        chapter_store,
        fact_revision_store,
        analysis_task_store,
        main_app_bridge,
        usage_event_store,
        world_structure_store,
    )

    mp = pytest.MonkeyPatch()
    try:
        upgrade_head(mp, TEST_PG_URL)
        bind_test_sessions(
            mp,
            TEST_PG_URL,
            [
                conversation_store,
                entity_dictionary_store,
                entity_override_store,
                chapter_fact_store,
                chapter_store,
                fact_revision_store,
                analysis_task_store,
                main_app_bridge,
                usage_event_store,
                world_structure_store,
            ],
        )
        yield
    finally:
        mp.undo()


@pytest.fixture()
async def novel_id(pg_schema) -> str:
    """建一个 AnalyzerNovel 行，teardown 级联删除（含其下所有行）。"""
    from shared.models.analyzer import AnalyzerNovel
    from src.db.database import async_session

    nid = f"aux-{uuid.uuid4().hex[:12]}"
    async with async_session() as session:
        session.add(AnalyzerNovel(id=nid, title="测试作品", total_chapters=3))
        await session.commit()
    yield nid
    async with async_session() as session:
        await session.execute(delete(AnalyzerNovel).where(AnalyzerNovel.id == nid))
        await session.commit()


# ─── conversation_store ─────────────────────────────────


async def test_conversation_roundtrip(novel_id):
    from src.db import conversation_store

    conv = await conversation_store.create_conversation(novel_id, title="聊聊剧情")
    assert conv["novel_id"] == novel_id
    assert conv["title"] == "聊聊剧情"

    got = await conversation_store.get_conversation(conv["id"])
    assert got is not None and got["id"] == conv["id"]

    msg = await conversation_store.add_message(
        conv["id"], "user", "主角是谁？", sources_json=[{"c": 1}]
    )
    assert msg["role"] == "user"
    assert msg["sources_json"] == [{"c": 1}]

    msgs = await conversation_store.list_messages(conv["id"])
    assert len(msgs) == 1
    assert msgs[0]["sources"] == [{"c": 1}]
    assert "sources_json" not in msgs[0]

    recent = await conversation_store.get_recent_messages(conv["id"])
    assert recent == [{"role": "user", "content": "主角是谁？"}]

    listed = await conversation_store.list_conversations(novel_id)
    assert len(listed) == 1
    assert listed[0]["message_count"] == 1

    await conversation_store.update_conversation_title(conv["id"], "新标题")
    assert (await conversation_store.get_conversation(conv["id"]))["title"] == "新标题"

    await conversation_store.delete_conversation(conv["id"])
    assert await conversation_store.get_conversation(conv["id"]) is None
    assert await conversation_store.list_messages(conv["id"]) == []


# ─── entity_dictionary_store ───────────────────────────


async def test_entity_dictionary_roundtrip(novel_id):
    from src.db import entity_dictionary_store
    from src.models.entity_dict import EntityDictEntry

    entries = [
        EntityDictEntry(name="林建国", entity_type="person", frequency=5,
                        confidence="high", aliases=["老林"], source="ch1",
                        sample_context="林建国走进房间"),
        EntityDictEntry(name="青云宗", entity_type="sect", frequency=2,
                        confidence="medium", aliases=[], source="ch2",
                        sample_context=None),
    ]
    assert await entity_dictionary_store.insert_batch(novel_id, entries) == 2

    all_entries = await entity_dictionary_store.get_all(novel_id)
    assert [e.name for e in all_entries] == ["林建国", "青云宗"]  # frequency DESC
    assert all_entries[0].aliases == ["老林"]

    persons = await entity_dictionary_store.get_by_type(novel_id, "person")
    assert len(persons) == 1 and persons[0].name == "林建国"

    # upsert 去重：同 name 更新
    await entity_dictionary_store.insert_batch(
        novel_id, [EntityDictEntry(name="林建国", entity_type="person", frequency=9,
                                   confidence="high", aliases=["老林", "建国"], source="ch1",
                                   sample_context=None)]
    )
    assert len(await entity_dictionary_store.get_all(novel_id)) == 2
    assert (await entity_dictionary_store.get_all(novel_id))[0].frequency == 9

    assert await entity_dictionary_store.delete_all(novel_id) == 2
    assert await entity_dictionary_store.get_all(novel_id) == []


async def test_prescan_status_roundtrip(novel_id):
    from src.db import entity_dictionary_store

    assert await entity_dictionary_store.get_prescan_status(novel_id) == "pending"
    await entity_dictionary_store.update_prescan_status(novel_id, "done")
    assert await entity_dictionary_store.get_prescan_status(novel_id) == "done"


# ─── entity_override_store ─────────────────────────────


async def test_entity_override_roundtrip(novel_id):
    from src.db import entity_override_store

    oid = await entity_override_store.save_override(
        novel_id, "alias_merge", "林建国",
        {"members": ["老林", "林建国"], "canonical": "林建国"},
    )
    assert oid > 0

    # 同键 upsert 返回同一行
    oid2 = await entity_override_store.save_override(
        novel_id, "alias_merge", "林建国", {"members": ["老林"]}
    )
    assert oid2 == oid

    overrides = await entity_override_store.load_overrides(novel_id)
    assert len(overrides) == 1
    assert overrides[0]["override_json"] == {"members": ["老林"]}
    # 契约键名（不含 novel_id）
    assert set(overrides[0]) == {"id", "override_type", "override_key",
                                 "override_json", "created_at"}

    assert await entity_override_store.delete_override(novel_id, oid) is True
    assert await entity_override_store.load_overrides(novel_id) == []

    await entity_override_store.save_override(novel_id, "alias_split", "老林", {"to": None})
    await entity_override_store.save_override(novel_id, "alias_merge", "青云", {"members": []})
    assert await entity_override_store.delete_all_overrides(novel_id) == 2


# ─── usage_event_store ─────────────────────────────────


async def test_usage_event_roundtrip(novel_id):
    from src.db import usage_event_store

    await usage_event_store.record_event("chapter_analyzed", {"ch": 1})
    await usage_event_store.record_event("chapter_analyzed", {"ch": 2})
    await usage_event_store.record_event("layout_generated", {})

    assert await usage_event_store.get_total_count() >= 3

    stats = {s["event_type"]: s["count"] for s in await usage_event_store.get_event_stats()}
    assert stats["chapter_analyzed"] >= 2
    assert stats["layout_generated"] >= 1

    trend = await usage_event_store.get_daily_trend()
    assert any(t["count"] >= 3 for t in trend)

    cleared = await usage_event_store.clear_all_events()
    assert cleared >= 3


# ─── world_structure_store ─────────────────────────────


async def test_world_structure_roundtrip(novel_id):
    from src.db import world_structure_store
    from src.models.world_structure import WorldStructure

    ws = WorldStructure.create_default(novel_id)
    ws.location_parents["甲城"] = "乙城"
    await world_structure_store.save(novel_id, ws)

    loaded = await world_structure_store.load(novel_id)
    assert loaded is not None
    assert loaded.location_parents["甲城"] == "乙城"

    # upsert 覆盖
    ws.location_parents["甲城"] = "丙城"
    await world_structure_store.save(novel_id, ws)
    assert (await world_structure_store.load(novel_id)).location_parents["甲城"] == "丙城"

    await world_structure_store.delete(novel_id)
    assert await world_structure_store.load(novel_id) is None


async def test_layer_layout_roundtrip(novel_id):
    from src.db import world_structure_store

    await world_structure_store.save_layer_layout(
        novel_id, "overworld", "hash1", {"nodes": []}, layout_mode="hierarchy",
        terrain_path=None,
    )
    got = await world_structure_store.load_layer_layout(novel_id, "overworld", "hash1")
    assert got is not None
    assert got["layout"] == {"nodes": []}
    assert got["layout_mode"] == "hierarchy"
    assert set(got) == {"layout", "layout_mode", "terrain_path", "created_at"}

    # 同键 upsert
    await world_structure_store.save_layer_layout(
        novel_id, "overworld", "hash1", {"nodes": [1]}, layout_mode="geographic",
        terrain_path="/tmp/x.png",
    )
    got2 = await world_structure_store.load_layer_layout(novel_id, "overworld", "hash1")
    assert got2["layout"] == {"nodes": [1]}
    assert got2["layout_mode"] == "geographic"

    await world_structure_store.delete_layer_layouts(novel_id)
    assert await world_structure_store.load_layer_layout(novel_id, "overworld", "hash1") is None
