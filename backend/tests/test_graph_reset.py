from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.exceptions import UpstreamError
from app.services import graph_query


@pytest.mark.asyncio
async def test_reset_graph_deletes_nodes_by_story_group(monkeypatch):
    calls: list[tuple[str, dict]] = []

    class FakeDriver:
        async def execute_query(self, query: str, *, params: dict):
            calls.append((query, params))

    async def fake_get_graphiti():
        return SimpleNamespace(driver=FakeDriver())

    monkeypatch.setattr(graph_query, "get_graphiti", fake_get_graphiti)

    await graph_query.reset_graph(12)

    assert len(calls) == 1
    assert calls[0][1] == {"gid": "story_12"}
    assert "DETACH DELETE n" in calls[0][0]


@pytest.mark.asyncio
async def test_reset_graph_reports_driver_failure(monkeypatch):
    class BrokenDriver:
        async def execute_query(self, query: str, *, params: dict):
            raise RuntimeError("neo4j unavailable")

    async def fake_get_graphiti():
        return SimpleNamespace(driver=BrokenDriver())

    monkeypatch.setattr(graph_query, "get_graphiti", fake_get_graphiti)

    with pytest.raises(UpstreamError, match="图谱清理失败"):
        await graph_query.reset_graph(12)
