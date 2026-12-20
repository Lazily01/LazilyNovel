"""人物快照必须使用各字段对应的事实类型，不靠通用搜索结果兜底。"""
from types import SimpleNamespace

import pytest

from app.services import memory_facts
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
from src.models.chapter_fact import ChapterFact
from src.services import alias_resolver, foreshadowing_service


@pytest.mark.asyncio
async def test_snapshot_uses_current_source_quote_and_typed_entries(monkeypatch):
    facts = [
        ChapterFact(novel_id="77", chapter_id=1, source_digest="current1",
            present_characters=["宁安"], characters=[{
                "name": "宁安", "appearance": "手臂受伤", "appearance_frame": "current",
                "appearance_evidence": "宁安的手臂被划伤了。",
            }], events=[{"summary": "宁安取回笔记", "type": "其他", "importance": "high", "actor": "宁安", "participants": ["宁安"]}]),
        ChapterFact(novel_id="77", chapter_id=2, source_digest="current2",
            present_characters=["宁安"], characters=[{
                "name": "宁安", "appearance": "伤口已包扎，心情平复", "appearance_frame": "current",
                "appearance_evidence": "临走时，宁安的伤口已包扎，呼吸也平稳下来。",
            }], events=[
                {"summary": "宁安与同事核对路线", "type": "其他", "importance": "high", "actor": "宁安", "participants": ["宁安", "同事"]},
                {"summary": "同事看着宁安的座位，叫来了老板", "type": "社交", "importance": "high", "actor": "同事", "participants": ["同事", "老板"]},
            ]),
        ChapterFact(novel_id="77", chapter_id=3, source_digest="current3", present_characters=[],
            characters=[{"name": "宁安", "appearance": "回忆中受伤", "appearance_frame": "flashback",
                         "appearance_evidence": "她记得宁安当年受伤。"}]),
        ChapterFact(novel_id="77", chapter_id=4, source_digest="", present_characters=["宁安"],
            characters=[{"name": "宁安", "appearance": "旧版未核实状态"}],
            events=[{"summary": "旧版未核实事件", "type": "其他", "importance": "high", "participants": ["宁安"]}]),
    ]
    # These two source-reader projections represent the completed independent
    # domain/support stages; later rows deliberately remain legacy/unverified.
    for fact in facts[:2]:
        fact.memory_contract_version = MEMORY_CONTRACT_VERSION
        fact.source_review_complete = True
        from src.extraction.semantic_review import collect_claims
        from src.models.chapter_fact import FactSemanticReview
        fact.semantic_reviews = [FactSemanticReview(claim_id=c['id'], **{k:v for k,v in c.items()if k!='id'},
            verdict='supported', category='persistent_state' if c['kind']=='state' else 'other',
            support_evidence=c['evidence'] or 'fixture source') for c in collect_claims(fact)]

    async def fake_facts(*args, **kwargs):
        return facts

    async def fake_aliases(*args, **kwargs):
        return {"小宁": "宁安"}

    async def fake_relationships(*args, **kwargs):
        return [{"target_name": "同事", "fact": "宁安与同事：合作"}]

    async def fake_foreshadowing(*args, **kwargs):
        assert kwargs == {"include_planned": False}
        return [
            {"name": "旧信来历", "content": "寄信者尚不明确", "status": "pending", "source_chapter": 1, "related": ["小宁"]},
            {"name": "已回答的线索", "content": "已经得到答案", "status": "paid_off", "source_chapter": 1, "related": ["宁安"]},
            {"name": "他人的秘密", "content": "与宁安无关", "status": "pending", "source_chapter": 2, "related": ["老板"]},
            {"name": "规划线索", "content": "尚未写入正文", "status": "pending", "source_chapter": 0, "related": ["宁安"]},
            {"name": "旧版线索", "content": "源版本未知", "status": "pending", "source_chapter": 4, "related": ["宁安"]},
        ]

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", fake_facts)
    monkeypatch.setattr(alias_resolver, "build_alias_map", fake_aliases)
    monkeypatch.setattr(memory_facts, "get_character_relationships", fake_relationships)
    monkeypatch.setattr(foreshadowing_service, "get_foreshadowing_list", fake_foreshadowing)
    result = await memory_facts.get_character_snapshot(77, "小宁")
    assert result["name"] == "宁安"
    assert result["last_chapter"] == 2
    assert result["last_appearance"] == "伤口已包扎，心情平复"
    assert result["key_events"] == ["第1章 【时层待核】宁安取回笔记", "第2章 【时层待核】宁安与同事核对路线"]
    assert result["pending_foreshadowing"] == ["旧信来历：寄信者尚不明确"]
    assert result["relationships"][0]["fact"] == "宁安与同事：合作"


@pytest.mark.asyncio
async def test_snapshot_unknown_presence_does_not_guess_from_name(monkeypatch):
    async def fake_facts(*args, **kwargs):
        return [ChapterFact(novel_id="77", chapter_id=3, source_digest="current",
            characters=[{"name": "宁安", "appearance": "旧版转述"}])]

    async def fake_aliases(*args, **kwargs):
        return {}

    async def fake_empty(*args, **kwargs):
        return []

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", fake_facts)
    monkeypatch.setattr(alias_resolver, "build_alias_map", fake_aliases)
    monkeypatch.setattr(memory_facts, "get_character_relationships", fake_empty)
    monkeypatch.setattr(foreshadowing_service, "get_foreshadowing_list", fake_empty)
    result = await memory_facts.get_character_snapshot(77, "宁安")
    assert result["last_chapter"] is None
    assert result["last_appearance"] == ""
    assert result["key_events"] == result["pending_foreshadowing"] == []


@pytest.mark.asyncio
async def test_snapshot_route_preserves_response_contract(monkeypatch):
    from app.routers import analysis

    async def fake_snapshot(story_id, name):
        assert (story_id, name) == (77, "宁安")
        return {"name": name, "last_chapter": 2, "last_appearance": "章末原句",
                "relationships": [], "key_events": ["事实事件"], "pending_foreshadowing": ["未解问题"]}

    monkeypatch.setattr(memory_facts, "get_character_snapshot", fake_snapshot)
    result = await analysis.character_snapshot(story=SimpleNamespace(id=77), name=" 宁安 ", db=None)
    assert result.model_dump(exclude_unset=True) == await fake_snapshot(77, "宁安")
