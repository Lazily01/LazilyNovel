"""CB-02（聊天检索信任边界）消费侧回归。

交接文档 consumer-boundary-review.json 的结论：search_graph 不开 verified_only、
事件输出不带叙事时层标记、不读作者勘误，却被 build_memory_injection 以
「基于作品事实检索」的名义注入对话。修复 = 与 get_story_world_state 共用
同一套信任边界（严格加载 + 时层标记 + 勘误覆盖），不另起一套。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from app.services import memory_facts, memory_inject  # noqa: E402
from src.models.chapter_fact import (  # noqa: E402
    ChapterFact,
    CharacterFact,
    EventFact,
    ForeshadowingFact,
)


def _fact(
    ch: int,
    *,
    characters: tuple = (),
    events: tuple = (),
    foreshadowing: tuple = (),
) -> ChapterFact:
    return ChapterFact(
        chapter_id=ch,
        novel_id="148",
        characters=list(characters),
        events=list(events),
        foreshadowing=list(foreshadowing),
        present_characters=[c.name for c in characters],
    )


def _correction_row(key: str, entity: str, payload: dict) -> dict:
    return {
        "id": 1,
        "override_type": "fact_correction",
        "override_key": key,
        "override_json": {"entity_key": entity, **payload},
    }


@pytest.fixture
def _load(monkeypatch):
    """替换 app 层 _load_chapter_facts：记录调用参数、返回注入的事实。"""
    holder: dict = {"facts": [], "calls": []}

    async def fake_load(novel_id, *, chapter_end=None, last_n=None, **kwargs):
        holder["calls"].append({"novel_id": novel_id, "chapter_end": chapter_end, **kwargs})
        return holder["facts"]

    monkeypatch.setattr(memory_facts, "_load_chapter_facts", fake_load)
    return holder


@pytest.fixture(autouse=True)
def _no_corrections(monkeypatch):
    async def empty(*args, **kwargs):
        return []

    monkeypatch.setattr(memory_facts, "_load_fact_corrections", empty)


# ── 1. 严格加载：检索不许把未审核事实当事实 ──


@pytest.mark.asyncio
async def test_search_graph_loads_verified_only(_load):
    _load["facts"] = [_fact(1)]
    await memory_facts.search_graph(148, "林澈")
    assert _load["calls"], "search_graph 应加载章节事实"
    assert _load["calls"][0].get("verified_only") is True


# ── 2. 叙事时层：梦境/转述/计划事件必须带标记 ──


@pytest.mark.asyncio
async def test_dream_event_stays_labeled(_load):
    _load["facts"] = [_fact(
        3, events=(EventFact(summary="林澈梦见月球爆炸", type="其他", narrative_frame="dream"),),
    )]
    out = await memory_facts.search_graph(148, "月球")
    facts = [e["fact"] for e in out["edges"]]
    assert facts and all("【梦境】" in f for f in facts), facts


@pytest.mark.asyncio
async def test_current_event_has_no_marker(_load):
    _load["facts"] = [_fact(
        3, events=(EventFact(summary="林澈推车走过坡道", type="旅行", narrative_frame="current"),),
    )]
    out = await memory_facts.search_graph(148, "坡道")
    assert out["edges"] and "【" not in out["edges"][0]["fact"]


# ── 3. 作者勘误优先：state/伏笔的作者修正覆盖检索结果 ──


@pytest.mark.asyncio
async def test_author_state_correction_overrides_character_node(_load, monkeypatch):
    _load["facts"] = [_fact(3, characters=(CharacterFact(name="江砚", appearance="左臂枪伤未愈"),))]

    async def one_correction(*args, **kwargs):
        return [_correction_row("char:江砚", "江砚", {
            "operation": "replace", "corrected_text": "左臂已痊愈",
        })]

    monkeypatch.setattr(memory_facts, "_load_fact_corrections", one_correction)
    out = await memory_facts.search_graph(148, "江砚")
    node = next(n for n in out["nodes"] if n["name"] == "江砚")
    assert "左臂已痊愈" in node["summary"]
    assert "枪伤未愈" not in node["summary"]


@pytest.mark.asyncio
async def test_author_foreshadowing_correction_overrides_node(_load, monkeypatch):
    _load["facts"] = [_fact(3, foreshadowing=(
        ForeshadowingFact(name="玉佩", content="玉佩藏在佛像后", canonical_id="148:3:玉佩"),
    ))]

    async def one_correction(*args, **kwargs):
        return [_correction_row("fs:148:3:玉佩", "148:3:玉佩", {
            "scope": "story", "field": "foreshadowing",
            "operation": "replace", "corrected_text": "玉佩其实早已被调包",
        })]

    monkeypatch.setattr(memory_facts, "_load_fact_corrections", one_correction)
    out = await memory_facts.search_graph(148, "玉佩")
    node = next(n for n in out["nodes"] if n["name"] == "玉佩")
    assert "早已被调包" in node["summary"]
    assert "佛像后" not in node["summary"]


# ── 4. 注入层：非当前时层必须随事实一起声明 ──


@pytest.mark.asyncio
async def test_injection_explains_frame_markers(monkeypatch):
    async def fake_search(story_id, query, num_results=20, **kwargs):
        return {"nodes": [], "edges": [{"fact": "第3章：【梦境】林澈梦见月球爆炸"}], "episodes": []}

    monkeypatch.setattr(memory_facts, "search_graph", fake_search)
    out = await memory_inject.build_memory_injection("月球爆炸是怎么回事", 148)
    assert "【梦境】" in out
    assert "不要当作已发生" in out or "不是当前" in out


@pytest.mark.asyncio
async def test_injection_fallback_uses_verified_world_state(monkeypatch):
    async def fake_search(story_id, query, num_results=20, **kwargs):
        return {"nodes": [], "edges": [], "episodes": []}

    seen: dict = {}

    async def fake_world(story_id, **kwargs):
        seen.update(kwargs)
        return {
            "characters": [{"name": "张三", "properties": {"personality": "谨慎"}}],
            "foreshadowing": [],
            "recent_events": [],
            "conflicts": [],
        }

    monkeypatch.setattr(memory_facts, "search_graph", fake_search)
    monkeypatch.setattr(memory_facts, "get_story_world_state", fake_world)
    out = await memory_inject.build_memory_injection("张三的动机是什么", 148, chapter_end=3)
    assert "张三" in out
    assert seen.get("verified_only") is True
    assert seen.get("chapter_end") == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("same_source", [True, False])
async def test_search_applies_chapter_state_before_matching(_load, monkeypatch, same_source):
    from app.services.scoped_memory_corrections import ChapterCorrectionSource

    _load["facts"] = [_fact(3, characters=(CharacterFact(name="角色甲", appearance="左臂受伤"),))]
    source = ChapterCorrectionSource(148, 803, 3, "a" * 64)

    async def corrections(*args):
        return [_correction_row("chapter:803:state", "角色甲", {
            "kind": "character", "scope": "chapter", "field": "state",
            "chapter_id": 803, "source_digest": ("a" if same_source else "b") * 64,
            "corrected_text": "左臂痊愈",
        })]

    async def current_source(*args, **kwargs):
        return source

    monkeypatch.setattr(memory_facts, "_load_fact_corrections", corrections)
    monkeypatch.setattr(memory_facts, "_correction_source", current_source)
    out = await memory_facts.search_graph(148, "痊愈", chapter_end=3)
    assert bool(out["nodes"]) is same_source
    if same_source:
        assert out["nodes"][0]["summary"] == "左臂痊愈"


@pytest.mark.asyncio
async def test_author_profile_can_match_without_automatic_candidate(_load, monkeypatch):
    async def corrections(*args):
        return [_correction_row("story:profile", "角色乙", {
            "kind": "character", "scope": "story", "field": "profile",
            "corrected_text": "永远保守秘密",
        })]

    monkeypatch.setattr(memory_facts, "_load_fact_corrections", corrections)
    out = await memory_facts.search_graph(148, "秘密", chapter_end=3)
    assert out["nodes"][0]["name"] == "角色乙"
    assert "作者设定" in out["nodes"][0]["summary"]


@pytest.mark.asyncio
async def test_unrecognized_event_frame_never_looks_current(_load):
    _load["facts"] = [_fact(3, events=(EventFact(
        summary="角色甲到达月球", type="其他", narrative_frame=None),))]
    out = await memory_facts.search_graph(148, "月球", chapter_end=3)
    assert "【时层待核】" in out["edges"][0]["fact"]
