"""Aliases derived from future or edited facts cannot change an earlier chapter."""
import asyncio
import hashlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()


@pytest.mark.asyncio
async def test_aliases_use_verified_sources_and_isolate_global_prescan(tmp_path, monkeypatch):
    import app.models  # noqa: F401
    from shared.database import Base
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact, AnalyzerEntityDictionary, AnalyzerNovel
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from src.db import database, entity_override_store
    from src.services.alias_resolver import build_alias_map, invalidate_alias_cache
    from src.services.alias_resolver import merge
    from src.services.entity_aggregator import chapter_facts

    engine = create_engine(f"sqlite:///{tmp_path / 'aliases.db'}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'aliases.db'}")
    Base.metadata.create_all(engine)
    novel_id = "93001"
    bodies = {1: "阿青现在叫自己小青。", 2: "已经修改的第二章。", 3: "未完成的第三章。",
              4: "已排除的第四章。", 5: "第五章才揭示老王也叫青龙。"}
    with Session(engine) as session:
        session.add(Story(id=93001, title="身份边界"))
        session.add(AnalyzerNovel(id=novel_id, story_id=93001, title="身份边界"))
        session.flush()
        for number, body in bodies.items():
            name, alias = {1: ("阿青", "小青"), 2: ("李红", "红狐"),
                3: ("赵峰", "山鹰"), 4: ("陈霞", "云雀"), 5: ("老王", "青龙")}[number]
            session.add(Chapter(story_id=93001, chapter_number=number, novel_content=f"<p>{body}</p>"))
            session.add(AnalyzerChapter(id=100 + number, novel_id=novel_id, chapter_num=number,
                title=str(number), content=body, is_excluded=number == 4))
            payload = {"characters": [{"name": name, "new_aliases": [alias]}],
                "source_digest": hashlib.sha256(("旧正文" if number == 2 else body).encode()).hexdigest()}
            session.add(AnalyzerChapterFact(id=200 + number, novel_id=novel_id, chapter_id=100 + number,
                fact_json=payload, llm_model="test", is_truncated=number == 3))
        session.add(AnalyzerEntityDictionary(id=300, novel_id=novel_id, name="幕后真名",
            aliases=["阿青", "小青"], entity_type="person", frequency=100, source="prescan"))
        session.commit()
    maker = async_sessionmaker(async_engine)
    monkeypatch.setattr(chapter_facts, "async_session", maker)
    monkeypatch.setattr(database, "async_session", maker)
    monkeypatch.setattr(merge, "async_session", maker)

    async def no_overrides(*args, **kwargs):
        return []

    monkeypatch.setattr(entity_override_store, "load_overrides", no_overrides)
    invalidate_alias_cache(novel_id)
    try:
        early = await build_alias_map(novel_id, chapter_end=1)
        assert early == {"小青": "阿青"}
        later = await build_alias_map(novel_id, chapter_end=5)
        assert later == {"小青": "阿青", "青龙": "老王"}
        assert await build_alias_map(novel_id, chapter_end=1) == early
        global_aliases = await build_alias_map(novel_id)
        assert global_aliases["阿青"] == "幕后真名"
        assert not {"红狐", "山鹰", "云雀"} & set(global_aliases)
        # 正文改完即使全局预扫仍有旧名字，本章来源不再支持的身份也不会缓存复活。
        with Session(engine) as session:
            session.query(Chapter).filter_by(story_id=93001, chapter_number=1).one().novel_content = "<p>第一章已经完全改写。</p>"
            session.commit()
        assert await build_alias_map(novel_id, chapter_end=1) == {}
    finally:
        invalidate_alias_cache(novel_id)
        await async_engine.dispose()
        engine.dispose()


@pytest.mark.asyncio
async def test_alias_map_and_override_metadata_reject_late_cache_write(monkeypatch):
    from src.db import entity_override_store
    from src.services.alias_resolver import cache, map_builder

    novel_id = "late-alias-reader"
    entered = asyncio.Event()
    release = asyncio.Event()

    async def merged(*args, **kwargs):
        return {"小青": "阿青"}, {"阿青": 1}

    async def cleaned(novel_id, aliases, **kwargs):
        return aliases

    async def overrides(*args, **kwargs):
        entered.set()
        await release.wait()
        return [{"override_type": "alias_merge", "override_json": {"canonical": "老王", "members": ["小青"]}}]

    monkeypatch.setattr(map_builder, "_build_merged", merged)
    monkeypatch.setattr(map_builder, "_remove_cross_character_aliases", cleaned)
    monkeypatch.setattr(entity_override_store, "load_overrides", overrides)
    cache.invalidate_alias_cache(novel_id)
    task = asyncio.create_task(map_builder.build_alias_map(novel_id, chapter_end=1))
    await entered.wait()
    cache.invalidate_alias_cache(novel_id)
    release.set()
    assert await task == {"小青": "老王"}
    assert cache._get_alias_map((novel_id, 1)) is None
    assert cache.get_detached_aliases(novel_id, chapter_end=1) == {}
    assert cache._alias_override_targets.get((novel_id, 1)) is None
    cache.invalidate_alias_cache(novel_id)
