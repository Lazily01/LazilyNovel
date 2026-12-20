"""作品记忆注入（memory_inject）测试。

用 mock 的 get_story_world_state 验证：角色/伏笔/事件的关键词匹配与无关消息过滤。
"""
from __future__ import annotations

import pytest

from app.services import memory_facts, memory_inject

_FAKE_WORLD = {
    "characters": [
        {
            "name": "张三",
            "properties": {"personality": "谨慎", "motivation": "复仇", "current_state": "逃亡中"},
        },
        {"name": "李四", "properties": {"personality": "豪爽"}},
    ],
    "foreshadowing": [
        {"name": "玉佩的下落", "properties": {"status": "待回收"}},
    ],
    "recent_events": [{"fact": "张三在山神庙遭遇伏击"}],
    "conflicts": [{"fact": "张李两家的世仇"}],
}


@pytest.fixture(autouse=True)
def _mock_world(monkeypatch):
    async def fake_world(story_id, **kwargs):
        return _FAKE_WORLD

    async def fake_search(story_id, query, num_results=20, **kwargs):
        return {"nodes": [], "edges": [], "episodes": []}

    monkeypatch.setattr(memory_facts, "get_story_world_state", fake_world)
    monkeypatch.setattr(memory_facts, "search_graph", fake_search)


@pytest.mark.asyncio
async def test_inject_character_by_name():
    out = await memory_inject.build_memory_injection("张三的动机是什么", 1)
    assert "张三" in out
    assert "复仇" in out


@pytest.mark.asyncio
async def test_inject_foreshadowing_by_segment():
    """中文无空格，靠滑窗片段匹配伏笔。"""
    out = await memory_inject.build_memory_injection("玉佩的伏笔什么时候收", 1)
    assert "玉佩" in out
    assert "待回收" in out


@pytest.mark.asyncio
async def test_inject_event_by_segment():
    out = await memory_inject.build_memory_injection("山神庙发生了什么", 1)
    assert "山神庙" in out


@pytest.mark.asyncio
async def test_no_inject_for_unrelated():
    out = await memory_inject.build_memory_injection("今天天气不错", 1)
    assert out == ""


@pytest.mark.asyncio
async def test_empty_message_no_inject():
    out = await memory_inject.build_memory_injection("", 1)
    assert out == ""


@pytest.mark.asyncio
async def test_both_retrieval_paths_obey_reading_chapter(monkeypatch):
    seen = []

    async def search(story_id, query, **kwargs):
        seen.append(("search", kwargs["chapter_end"]))
        return {"nodes": [], "edges": []}

    async def world(story_id, **kwargs):
        seen.append(("world", kwargs["chapter_end"]))
        assert kwargs["include_planned_foreshadowing"] is False
        return _FAKE_WORLD

    monkeypatch.setattr(memory_facts, "search_graph", search)
    monkeypatch.setattr(memory_facts, "get_story_world_state", world)
    assert "张三" in await memory_inject.build_memory_injection("张三", 1, chapter_end=3)
    assert seen == [("search", 3), ("world", 3)]
