"""PG 集成测试：辅助 store 层（会话/实体词典/实体覆写/埋点/世界结构/WS覆写）ORM 化后的往返契约。

默认跳过（integration + TEST_POSTGRES_URL）。fixture 只做幂等 upgrade head，
不重置 schema；测试用随机 novel_id 自清理。
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import delete

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("TEST_POSTGRES_URL"),
        reason="TEST_POSTGRES_URL 未设置：需要真实 Postgres（含 pgvector）",
    ),
]

TEST_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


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
        main_app_bridge,
        usage_event_store,
        world_structure_override_store,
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
                main_app_bridge,
                usage_event_store,
                world_structure_override_store,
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


# ─── world_structure_override_store ────────────────────


async def test_ws_override_roundtrip(novel_id):
    from src.db import world_structure_override_store

    oid = await world_structure_override_store.save_override(
        novel_id, "location_layer", "甲城", {"layer_id": "sky"}
    )
    assert oid > 0

    # 同键 upsert 同一行
    assert await world_structure_override_store.save_override(
        novel_id, "location_layer", "甲城", {"layer_id": "underground"}
    ) == oid

    keys = await world_structure_override_store.get_overridden_keys(novel_id)
    assert keys == {("location_layer", "甲城")}

    overrides = await world_structure_override_store.load_overrides(novel_id)
    assert len(overrides) == 1
    assert overrides[0]["override_json"] == {"layer_id": "underground"}

    assert await world_structure_override_store.delete_override(novel_id, oid) is True
    assert await world_structure_override_store.load_overrides(novel_id) == []


# ─── world_structure_store.load_with_overrides ─────────


async def test_load_with_overrides(novel_id):
    from src.db import world_structure_store
    from src.models.world_structure import WorldStructure

    ws = WorldStructure.create_default(novel_id)
    await world_structure_store.save(novel_id, ws)

    # 无覆写时原样返回
    plain = await world_structure_store.load_with_overrides(novel_id)
    assert "甲城" not in plain.location_layer_map

    from src.db import world_structure_override_store

    await world_structure_override_store.save_override(
        novel_id, "location_layer", "甲城", {"layer_id": "sky"}
    )
    overridden = await world_structure_store.load_with_overrides(novel_id)
    assert overridden.location_layer_map["甲城"] == "sky"
