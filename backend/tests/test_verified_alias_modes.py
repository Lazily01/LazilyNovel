"""Verified alias reads isolate old output, global guesses and cache metadata."""
import hashlib

import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from src.models.chapter_fact import ChapterFact, FactSemanticReview
from src.extraction.semantic_review import collect_claims
from src.services.alias_resolver import cache, map_builder, merge


def reviewed_fact(novel_id, number, body, name, alias):
    fact = ChapterFact(novel_id=novel_id, chapter_id=number,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True,
        present_characters=[name], characters=[{"name": name, "new_aliases": [alias],
            "presence_evidence": body, "presence_frame": "current"}])
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"],
        **{key: value for key, value in claim.items() if key != "id"},
        verdict="supported", reason="原文明示称呼指向同一人", support_evidence=body,
        category="established_reference" if claim["kind"] == "identity" else "other")
        for claim in collect_claims(fact)]
    return fact


@pytest.fixture
async def alias_storage(tmp_path, monkeypatch):
    import app.models  # noqa: F401
    from shared.database import Base
    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact, AnalyzerEntityDictionary, AnalyzerNovel
    from shared.models.chapter import Chapter
    from shared.models.story import Story
    from src.db import database, entity_override_store
    from src.services.entity_aggregator import chapter_facts

    engine = create_engine(f"sqlite:///{tmp_path / 'alias-modes.db'}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'alias-modes.db'}")
    Base.metadata.create_all(engine)
    novel_id = "93101"
    bodies = {1: "宁安也叫小宁。", 2: "周航也叫周小航。", 3: "赵明也叫赵小明。"}
    with Session(engine) as session:
        session.add(Story(id=int(novel_id), title="来源模式"))
        session.add(AnalyzerNovel(id=novel_id, title="来源模式"))
        session.flush()
        for number, name, alias in ((1, "宁安", "小宁"), (2, "周航", "周小航"), (3, "赵明", "赵小明")):
            body = bodies[number]
            fact = reviewed_fact(novel_id, number, body, name, alias)
            if number == 1:
                fact.memory_contract_version = 0
                fact.semantic_reviews = None
                fact.source_review_complete = False
            if number == 3:
                fact.source_review_complete = False
            session.add(Chapter(story_id=int(novel_id), chapter_number=number, novel_content=f"<p>{body}</p>"))
            session.add(AnalyzerChapter(id=100 + number, novel_id=novel_id,
                chapter_num=number, title=str(number), content=body))
            session.add(AnalyzerChapterFact(id=200 + number, novel_id=novel_id,
                chapter_id=100 + number, fact_json=fact.model_dump(), llm_model="scripted"))
        session.add(AnalyzerEntityDictionary(id=300, novel_id=novel_id, name="幕后真名",
            aliases=["周航", "周小航"], entity_type="person", frequency=100, source="prescan"))
        session.commit()
    maker = async_sessionmaker(async_engine)
    monkeypatch.setattr(database, "async_session", maker)
    monkeypatch.setattr(chapter_facts, "async_session", maker)
    monkeypatch.setattr(merge, "async_session", maker)
    monkeypatch.setattr(entity_override_store, "async_session", maker)
    cache.invalidate_alias_cache(novel_id)
    try:
        yield engine, novel_id
    finally:
        cache.invalidate_alias_cache(novel_id)
        await async_engine.dispose()
        engine.dispose()


@pytest.mark.asyncio
async def test_verified_aliases_exclude_old_and_incomplete_sources_and_global_prescan(alias_storage):
    _, novel_id = alias_storage
    default = await map_builder.build_alias_map(novel_id)
    assert default["小宁"] == "宁安"
    assert default["赵小明"] == "赵明"
    assert default["周航"] == "幕后真名"
    verified = await map_builder.build_alias_map(novel_id, verified_only=True)
    assert verified == {"周小航": "周航"}
    assert await map_builder.build_alias_map(novel_id) == default
    assert await map_builder.build_alias_map(novel_id, verified_only=True) == verified
    assert cache._alias_cache[novel_id] == default
    assert cache._alias_cache[(novel_id, None, True)] == verified


@pytest.mark.asyncio
async def test_mode_specific_override_conflicts_detached_names_and_targets_do_not_intermix(alias_storage):
    from shared.models.analyzer import AnalyzerEntityOverride
    engine, novel_id = alias_storage
    with Session(engine) as session:
        session.add(AnalyzerEntityOverride(id=400, novel_id=novel_id,
            override_type="alias_merge", override_key="周航", override_json={
                "canonical": "周航", "members": ["周小航"],
                "auto_snapshot": {"周小航": "幕后真名"},
            }))
        session.add(AnalyzerEntityOverride(id=401, novel_id=novel_id,
            override_type="alias_split", override_key="宁安", override_json={
                "source": "宁安", "aliases": ["小宁"], "to": None,
            }))
        session.commit()
    default = await map_builder.build_alias_map(novel_id)
    await map_builder.build_alias_map(novel_id, verified_only=True)
    assert default["周小航"] == "周航" and "周航" not in default
    assert cache.get_alias_conflicts(novel_id) == set()
    assert cache.get_alias_conflicts(novel_id, verified_only=True) == {"周小航"}
    assert cache.get_detached_aliases(novel_id) == {"宁安": {"小宁"}}
    assert cache.get_detached_aliases(novel_id, verified_only=True) == {"宁安": {"小宁"}}
    assert cache._alias_detached[novel_id] is not cache._alias_detached[(novel_id, None, True)]
    assert await cache.get_override_targets(novel_id, verified_only=True) == {"周航": {"周小航"}, "小宁": {"小宁"}, "宁安": {"小宁"}}


@pytest.mark.asyncio
async def test_other_session_body_edit_invalidates_cache_without_memory_facts_listeners(alias_storage):
    from shared.models.chapter import Chapter
    engine, novel_id = alias_storage
    original = await map_builder.build_alias_map(novel_id, chapter_end=1)
    assert original == {"小宁": "宁安"}
    # Emulate another worker: it cannot increment this process's generation.
    generation = cache._alias_generation(novel_id)
    key = cache._alias_cache_key(novel_id, 1)
    previous_signature = cache._alias_source_signatures[key]
    with Session(engine) as session:
        session.query(Chapter).filter_by(story_id=int(novel_id), chapter_number=1).one().novel_content = "<p>只剩空屋。</p>"
        session.commit()
    # Some suites load optional listeners, but source validation must work with
    # or without those callbacks; a stale cache can be retained deliberately.
    cache._alias_cache[key] = original
    cache._alias_source_signatures[key] = previous_signature
    cache._alias_generations[novel_id] = generation
    assert await map_builder.build_alias_map(novel_id, chapter_end=1) == {}


@pytest.mark.asyncio
async def test_verified_mode_keeps_author_plan_names_and_explicit_alias_override(monkeypatch):
    from src.db import entity_override_store
    from src.services.entity_aggregator import chapter_facts
    plan = ChapterFact(novel_id="author-alias-plan", chapter_id=0,
        characters=[{"name": "林悦", "new_aliases": ["林小悦"]}])

    async def facts(*args, **kwargs):
        assert kwargs.get("verified_only") is True
        return [plan] if args[0] == "author-alias-plan" else []

    async def signature(*args, **kwargs):
        return "stable-source"

    async def overrides(*args, **kwargs):
        return [{"override_type": "alias_merge", "override_json": {
            "canonical": "林悦", "members": ["作者称呼"],
        }}]

    monkeypatch.setattr(chapter_facts, "_load_chapter_facts", facts)
    monkeypatch.setattr(map_builder, "alias_source_signature", signature)
    monkeypatch.setattr(entity_override_store, "load_overrides", overrides)
    cache.invalidate_alias_cache("author-alias-plan")
    try:
        aliases = await map_builder.build_alias_map("author-alias-plan", verified_only=True)
        assert aliases == {"林小悦": "林悦", "作者称呼": "林悦"}
        # An explicit author declaration remains usable even before there are
        # any verified written characters; it is never restored from prescan.
        assert await map_builder.build_alias_map("empty-author-alias", verified_only=True) == {"作者称呼": "林悦"}
    finally:
        cache.invalidate_alias_cache("author-alias-plan")
        cache.invalidate_alias_cache("empty-author-alias")


@pytest.mark.asyncio
async def test_missing_signature_rebuilds_instead_of_reusing_cached_aliases(monkeypatch):
    novel_id = "unavailable-signature"
    current = {"小宁": "宁安"}
    calls = []
    async def signature(*args, **kwargs):
        raise RuntimeError("signature unavailable")
    async def merged(*args, **kwargs):
        calls.append(1)
        return dict(current), {"宁安": 1}
    async def clean(novel_id, aliases, **kwargs):
        return aliases
    async def overrides(novel_id, aliases, **kwargs):
        return aliases
    monkeypatch.setattr(map_builder, "alias_source_signature", signature)
    monkeypatch.setattr(map_builder, "_build_merged", merged)
    monkeypatch.setattr(map_builder, "_remove_cross_character_aliases", clean)
    monkeypatch.setattr(map_builder, "_apply_user_overrides", overrides)
    cache.invalidate_alias_cache(novel_id)
    try:
        assert await map_builder.build_alias_map(novel_id) == {"小宁": "宁安"}
        current.clear()
        assert await map_builder.build_alias_map(novel_id) == {}
        assert len(calls) == 2 and cache._get_alias_map(novel_id) is None
    finally:
        cache.invalidate_alias_cache(novel_id)


@pytest.mark.asyncio
async def test_verified_identity_is_not_remerged_by_name_suffix_frequency(monkeypatch):
    novel_id = "reviewed-independent-names"
    async def signature(*args, **kwargs):
        return "stable-source"
    async def merged(*args, **kwargs):
        return {"乙客": "二乐", "甲客": "许二乐"}, {"二乐": 1, "许二乐": 10}
    async def unchanged(novel_id, aliases, **kwargs):
        return aliases
    monkeypatch.setattr(map_builder, "alias_source_signature", signature)
    monkeypatch.setattr(map_builder, "_build_merged", merged)
    monkeypatch.setattr(map_builder, "_remove_cross_character_aliases", unchanged)
    monkeypatch.setattr(map_builder, "_apply_user_overrides", unchanged)
    cache.invalidate_alias_cache(novel_id)
    try:
        assert (await map_builder.build_alias_map(novel_id))["二乐"] == "许二乐"
        assert await map_builder.build_alias_map(novel_id, verified_only=True) == {"乙客": "二乐", "甲客": "许二乐"}
    finally:
        cache.invalidate_alias_cache(novel_id)


@pytest.mark.asyncio
async def test_source_change_during_build_cannot_return_or_cache_an_obsolete_identity(monkeypatch):
    novel_id = "changed-during-alias-build"
    signatures = iter(("before", "after"))
    async def signature(*args, **kwargs):
        return next(signatures)
    async def merged(*args, **kwargs):
        return {"小宁": "宁安"}, {"宁安": 1}
    async def unchanged(novel_id, aliases, **kwargs):
        return aliases
    monkeypatch.setattr(map_builder, "alias_source_signature", signature)
    monkeypatch.setattr(map_builder, "_build_merged", merged)
    monkeypatch.setattr(map_builder, "_remove_cross_character_aliases", unchanged)
    monkeypatch.setattr(map_builder, "_apply_user_overrides", unchanged)
    cache.invalidate_alias_cache(novel_id)
    try:
        assert await map_builder.build_alias_map(novel_id, verified_only=True) == {}
        assert cache._get_alias_map(cache._alias_cache_key(novel_id, verified_only=True)) is None
    finally:
        cache.invalidate_alias_cache(novel_id)
