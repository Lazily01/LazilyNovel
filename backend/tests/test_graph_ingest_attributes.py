"""图谱灌入轻量版回归测试：必须调用属性提取。

回归保护：8-09 后 `_light_add_episode` 曾跳过 `extract_attributes_from_nodes`，
导致所有角色 attributes 为空（质量对比 8-07 完整版严重下降）。
这里固化「实体抽取后必须补属性/摘要提取」的契约。
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

import pytest


@pytest.mark.asyncio
async def test_light_add_episode_calls_attribute_extraction():
    """_light_add_episode 必须调用 extract_attributes_from_nodes 补属性。"""
    from app.services.graph_ingest import _light_add_episode

    # 构造最小 graphiti mock
    graphiti = MagicMock()
    graphiti.clients = MagicMock()

    # 节点 mock：extract_nodes 返回的实体
    node = MagicMock()
    node.labels = ["Entity", "Character"]
    node.attributes = None
    node.summary = ""
    node.uuid = "n1"

    # episode mock
    episode = MagicMock()
    episode.uuid = "ep1"
    episode.entity_edges = []

    with patch(
        "graphiti_core.utils.maintenance.node_operations.extract_nodes",
        AsyncMock(return_value=([node], {"n1": [0]})),
    ), patch(
        "graphiti_core.utils.maintenance.edge_operations.extract_edges",
        AsyncMock(return_value=[]),
    ), patch(
        "graphiti_core.utils.maintenance.node_operations.extract_attributes_from_nodes",
        AsyncMock(return_value=[node]),
    ) as mock_attrs, patch(
        "graphiti_core.utils.bulk_utils.add_nodes_and_edges_bulk",
        AsyncMock(),
    ), patch(
        "graphiti_core.utils.maintenance.edge_operations.build_episodic_edges",
        return_value=[],
    ):
        await _light_add_episode(
            graphiti,
            name="第1章 测试",
            episode_body="内容",
            source_description="小说章节",
            reference_time=datetime(2026, 8, 1, tzinfo=timezone.utc),
            group_id="story_1",
            previous_episodes=[],
            entity_types={},
            edge_types={},
            edge_type_map={},
            custom_extraction_instructions="",
        )

    # 关键断言：属性提取被调用（否则角色 attributes 全空）
    assert mock_attrs.await_count == 1, (
        "extract_attributes_from_nodes 必须被调用——跳过它会导致角色属性全空（8-09 质量回归根因）"
    )
