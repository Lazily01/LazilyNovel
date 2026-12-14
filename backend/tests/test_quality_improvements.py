"""Unit tests for speed and extraction-quality upgrades."""
from __future__ import annotations

import asyncio

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from src.extraction.chapter_fact_extractor.extractor import ChapterFactExtractor  # noqa: E402
from src.extraction.fact_validator._functions import _is_generic_person  # noqa: E402
from src.extraction.post_validate import apply_deterministic_fixes  # noqa: E402
from src.infra.llm_client import LlmUsage  # noqa: E402
from src.models.chapter_fact import ChapterFact, ForeshadowingFact  # noqa: E402
from src.models.entity_dict import EntityDictEntry  # noqa: E402
from src.extraction.entity_pre_scanner import EntityPreScanner  # noqa: E402


def test_post_validate_filters_character_concepts_and_renames_bare_person_hooks():
    body = "李血头在医院管卖血。许三观卖血挣了三十五块钱，说要留着办一件大事情。根龙也想去娶桂花。"
    fact = ChapterFact(
        novel_id="192",
        chapter_id=3,
        characters=[
            {"name": "许三观", "new_aliases": ["三观"]},
            {"name": "许玉兰", "new_aliases": ["油条西施"]},
            {"name": "李血头", "new_aliases": ["李秃头"]},
            {"name": "根龙", "new_aliases": []},
        ],
        foreshadowing=[
            {
                "name": "许三观",
                "status": "pending",
                "content": "许三观第一次卖血挣了钱，说要花在大事情上面，尚未揭晓用途",
                "seed_evidence": "许三观卖血挣了三十五块钱，说要留着办一件大事情。",
            },
            {
                "name": "根龙",
                "status": "pending",
                "content": "根龙也想去娶桂花，但婚事还没着落",
                "seed_evidence": "根龙也想去娶桂花。",
            },
        ],
        new_concepts=[
            {"name": "卖血", "category": "习俗", "definition": "村民去医院卖血换钱"},
            {"name": "李血头", "category": "职业", "definition": "医院里管卖血的人"},
            {"name": "油条西施", "category": "称号", "definition": "许玉兰的绰号"},
        ],
    )
    apply_deterministic_fixes(fact, body)
    assert [c.name for c in fact.new_concepts] == ["卖血"]
    names = [fs.name for fs in fact.foreshadowing]
    assert "许三观" not in names and "根龙" not in names
    assert names[0] == "许三观第一次卖血挣了钱"
    assert names[1] == "根龙也想去娶桂花"


def test_generic_deictic_bystanders_and_neighbors_are_demoted():
    known = {"许三观", "许一乐", "那个男孩"}
    assert _is_generic_person("那个男孩", "realistic", known_names=known) is not None
    assert _is_generic_person("那个男孩的哥哥", "realistic", known_names=known) is not None
    assert _is_generic_person("邻居", "realistic", known_names=known) is not None
    assert _is_generic_person("许一乐", "realistic", known_names=known) is None


@pytest.mark.asyncio
async def test_segmented_extraction_runs_in_parallel_and_preserves_order():
    started: list[str] = []
    released = asyncio.Event()

    class MockLLM:
        async def generate(self, **kwargs):
            prompt = kwargs["prompt"]
            tag = "seg1" if "第一段" in prompt else "seg2"
            started.append(tag)
            if len(started) == 2:
                released.set()
            await asyncio.wait_for(released.wait(), timeout=2.0)
            char_name = "许三观" if tag == "seg1" else "许玉兰"
            return {
                "characters": [{"name": char_name}],
                "events": [{"summary": tag, "type": "其他", "actor": char_name, "evidence": f"{tag}原文", "narrative_frame": "current"}],
                "present_characters": [char_name],
                "scene_contexts": [],
            }, LlmUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)

    extractor = ChapterFactExtractor(MockLLM())
    merged, usage = await extractor._extract_segmented("sys", "192", 3, ["第一段：seg1原文", "第二段：seg2原文"])
    assert set(started) == {"seg1", "seg2"}
    assert [e.summary for e in merged.events] == ["seg1", "seg2"]
    assert usage.total_tokens == 30


@pytest.mark.asyncio
async def test_resolve_missing_payoff_targets_and_light_closure():
    cand = {"id": "192:3:卖血钱用途", "name": "卖血钱用途", "source_chapter": 3, "source_digest": "d3", "content": "卖血钱花在哪里"}
    fact = ChapterFact(
        novel_id="192",
        chapter_id=4,
        foreshadowing=[
            ForeshadowingFact(
                name="卖血钱用途",
                status="paid_off",
                payoff_of=None,
                payoff_evidence="这三十五块钱打算花在娶女人上。",
                resolution="打算花在娶女人上",
            )
        ],
    )
    ChapterFactExtractor._resolve_missing_payoff_targets(fact, {cand["id"]: cand})
    assert fact.foreshadowing[0].payoff_of == "192:3:卖血钱用途"


def test_prescan_promotes_formal_surname_name_and_reads_genre():
    scanner = EntityPreScanner()
    cands = [
        EntityDictEntry(name="一乐", entity_type="person", frequency=150, source="jieba"),
        EntityDictEntry(name="许一乐", entity_type="person", frequency=20, source="jieba"),
        EntityDictEntry(name="丝厂", entity_type="org", frequency=40, source="jieba"),
    ]
    llm_result = {
        "genre_hint": "realistic",
        "entities": [
            {"name": "一乐", "type": "person", "confidence": "high"},
            {"name": "许一乐", "type": "person", "confidence": "high"},
            {"name": "丝厂", "type": "org", "confidence": "high"},
        ],
        "alias_groups": [["一乐", "许一乐"]],
        "rejected": [],
    }
    merged = scanner._merge_llm_results(cands, llm_result)
    names = {c.name: c for c in merged}
    assert "许一乐" in names
    assert "一乐" not in names
    assert names["许一乐"].aliases == ["一乐"]
    assert names["许一乐"].frequency == 150
