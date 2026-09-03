"""PG 集成测试：聚合/检索层 ORM 化后的往返契约。

默认跳过（integration + TEST_POSTGRES_URL）。用随机 novel_id 自清理。
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from pg_helpers import bind_test_sessions, upgrade_head  # noqa: E402

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("TEST_POSTGRES_URL"),
        reason="TEST_POSTGRES_URL 未设置：需要真实 Postgres（含 pgvector）",
    ),
]

TEST_PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


@pytest.fixture()
def pg_schema():
    # function 级：每个测试自己的引擎/事件循环，避免跨循环复用连接
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.db import database as db_mod
    from src.services import entity_aggregator, foreshadowing_service
    from src.services.alias_resolver import merge as alias_merge
    from src.services.alias_resolver import build_alias_map

    mp = pytest.MonkeyPatch()
    try:
        upgrade_head(mp, TEST_PG_URL)
        # 各消费模块在导入期已把 async_session 绑定到模块局部名，
        # 必须逐个重绑（db 模块本身供测试 seeding 用）
        bind_test_sessions(mp, TEST_PG_URL, [db_mod, entity_aggregator.chapter_facts, alias_merge, foreshadowing_service])
        yield
    finally:
        mp.undo()


def _fact(characters: list[str], locations: list[str], relationships: list[tuple[str, str, str]]) -> dict:
    return {
        "chapter_id": 0,
        "novel_id": "",
        "characters": [{"name": n, "role": "main"} for n in characters],
        "locations": [{"name": l, "type": "city", "parent": None} for l in locations],
        "relationships": [
            {"person_a": a, "person_b": b, "relation_type": r} for a, b, r in relationships
        ],
        "events": [],
        "item_events": [],
        "org_events": [],
        "new_concepts": [],
        "foreshadowing": [
            {"name": "隐藏身份", "content": "主角身份成谜", "status": "pending"},
        ],
        "world_declarations": [],
    }


@pytest.fixture()
async def seeded(pg_schema) -> str:
    """建 AnalyzerNovel + 两章事实（角色/地点/关系/伏笔）。"""
    from sqlalchemy import delete as sa_delete

    from shared.models.analyzer import (
        AnalyzerChapter,
        AnalyzerChapterFact,
        AnalyzerEntityDictionary,
        AnalyzerNovel,
    )
    from src.db.database import async_session

    nid = f"9{uuid.uuid4().hex[:8]}"  # 数字型 id：幻觉守卫按主应用 story_id 校验
    async with async_session() as session:
        session.add(AnalyzerNovel(id=nid, title="聚合测试", total_chapters=2))
        await session.flush()
        ch1 = AnalyzerChapter(novel_id=nid, chapter_num=1, title="第1章", analysis_status="done")
        ch2 = AnalyzerChapter(novel_id=nid, chapter_num=2, title="第2章", analysis_status="done")
        session.add_all([ch1, ch2])
        await session.flush()
        f1 = _fact(["张三", "李四"], ["京城", "江南"], [("张三", "李四", "盟友")])
        f1["chapter_id"] = ch1.id
        f1["novel_id"] = nid
        f2 = _fact(["张三"], ["京城"], [])
        f2["chapter_id"] = ch2.id
        f2["novel_id"] = nid
        session.add_all([
            AnalyzerChapterFact(novel_id=nid, chapter_id=ch1.id, fact_json=f1),
            AnalyzerChapterFact(novel_id=nid, chapter_id=ch2.id, fact_json=f2),
            AnalyzerEntityDictionary(novel_id=nid, name="张三", entity_type="person",
                                     frequency=12, source="fact", aliases=["铁柱"]),
        ])
        await session.commit()
    yield nid
    async with async_session() as session:
        await session.execute(sa_delete(AnalyzerNovel).where(AnalyzerNovel.id == nid))
        await session.commit()


async def test_load_chapter_facts_and_aggregate_person(seeded):
    from src.services import entity_aggregator

    facts = await entity_aggregator._load_chapter_facts(seeded)
    assert len(facts) == 2
    assert {c.name for f in facts for c in f.characters} == {"张三", "李四"}

    profile = await entity_aggregator.aggregate_person(seeded, "张三")
    assert profile.name == "张三"
    # 跨两章出现 → appearances 里应有两条记录
    assert profile.stats["chapter_count"] == 2


async def test_build_alias_map(seeded):
    from src.services.alias_resolver import build_alias_map

    alias_map = await build_alias_map(seeded)
    # {alias: canonical}；canonical 自身不映射（见 map_builder 契约）
    assert alias_map.get("铁柱") == "张三"


async def test_get_all_entities(seeded):
    from src.services import entity_aggregator

    entities = await entity_aggregator.get_all_entities(seeded)
    names = {e.name for e in entities}
    assert {"张三", "李四", "京城", "江南"} <= names  # 人物 + 地点都聚合进来


async def test_foreshadowing_list(seeded):
    from src.services import foreshadowing_service

    fs = await foreshadowing_service.get_foreshadowing_list(seeded)
    assert len(fs) == 1
    assert fs[0]["name"] == "隐藏身份"
