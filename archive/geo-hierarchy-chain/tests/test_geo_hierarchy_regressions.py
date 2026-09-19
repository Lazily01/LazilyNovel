from collections import Counter

import pytest


def test_consolidator_removes_unvoted_synthetic_roots_from_realistic_story():
    from analysis_engine.src.services.hierarchy_consolidator import consolidate_hierarchy

    parents = {
        "主世界": "天下",
        "医院": "主世界",
        "医院厕所": "医院",
        "五星桥": "医院厕所",
    }
    tiers = {
        "天下": "world",
        "主世界": "continent",
        "医院": "building",
        "医院厕所": "building",
        "五星桥": "site",
    }

    new_parents, new_tiers = consolidate_hierarchy(
        parents,
        tiers,
        novel_genre_hint=None,
        # Legacy VoteBuilder copied persisted parents into votes, so synthetic
        # roots can appear here despite never occurring in the manuscript.
        parent_votes={
            "医院": Counter({"主世界": 1}),
            "主世界": Counter({"天下": 1}),
            "医院厕所": Counter({"医院": 4}),
        },
    )

    assert "天下" not in new_tiers
    assert "主世界" not in new_tiers
    assert "天下" not in new_parents.values()
    assert "主世界" not in new_parents.values()
    assert new_parents["医院厕所"] == "医院"


@pytest.mark.asyncio
async def test_edmonds_emits_deletions_for_stale_synthetic_parent_edges():
    from analysis_engine.src.services.geo_skills.edmonds_resolver import EdmondsResolver
    from analysis_engine.src.services.geo_skills.snapshot import HierarchySnapshot

    snapshot = HierarchySnapshot(
        location_parents={
            "主世界": "天下",
            "医院": "主世界",
            "医院厕所": "医院",
        },
        location_tiers={
            "天下": "world",
            "主世界": "continent",
            "医院": "building",
            "医院厕所": "building",
        },
        parent_votes={"医院厕所": Counter({"医院": 4})},
        location_frequencies=Counter({"医院": 10, "医院厕所": 2}),
        chapter_settings={},
        location_chapters={},
        novel_genre_hint="",
    )

    result = await EdmondsResolver().execute(snapshot)

    assert result.parent_overrides["主世界"] is None
    assert result.parent_overrides["医院"] is None
    assert result.parent_overrides["医院厕所"] == "医院"


@pytest.mark.asyncio
async def test_consolidator_skill_deletes_stale_synthetic_tiers_on_apply():
    from analysis_engine.src.services.geo_skills.consolidator_skill import ConsolidatorSkill
    from analysis_engine.src.services.geo_skills.snapshot import HierarchySnapshot

    snapshot = HierarchySnapshot(
        location_parents={"主世界": "天下", "医院": "主世界"},
        location_tiers={"天下": "world", "主世界": "continent", "医院": "building"},
        parent_votes={},
        location_frequencies=Counter({"医院": 10}),
        chapter_settings={},
        location_chapters={},
        novel_genre_hint="urban",
    )

    result = await ConsolidatorSkill().execute(snapshot)
    cleaned = snapshot.apply(result)

    assert "天下" not in cleaned.location_tiers
    assert "主世界" not in cleaned.location_tiers
    assert "天下" not in cleaned.location_parents
    assert "主世界" not in cleaned.location_parents


def test_realistic_preview_guard_rejects_llm_lateral_edges_and_preserves_saved_edges():
    from types import SimpleNamespace

    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.api.routes.world_structure.rebuild import (
        _RebuildState,
        _guard_realistic_preview,
    )

    saved = {
        "缫丝车间": "丝厂",
        "胜利饭店": "五星桥",
    }
    ws = SimpleNamespace(novel_genre_hint=None, location_parents=saved)
    ctx = _RebuildState(
        novel_id="96",
        novel={},
        ws=ws,
        agent=None,
        llm_review_used=False,
        resolved_parents={
            "胜利饭店": "五星桥",
            "医院": "许三观家",
            "许三观家": "许玉兰家",
        },
        new_parents={
            "胜利饭店": "五星桥",
            "医院": "五星桥",
            "许三观家": "五星桥",
        },
        new_tiers={
            "缫丝车间": "site",
            "丝厂": "site",
            "胜利饭店": "building",
            "五星桥": "site",
            "医院": "building",
            "许三观家": "building",
        },
    )

    rejected, restored = _guard_realistic_preview(ctx)

    assert (rejected, restored) == (3, 1)
    assert ctx.new_parents == saved
