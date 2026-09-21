"""Visualization data aggregation from ChapterFacts.

Provides data for 3 views: graph, timeline, factions.
All functions accept chapter_start/chapter_end to filter by range.

地图视图随 geo/地图链归档（2026-09-21，ADR-0002 执行）——map/layout 及其
依赖的 map_layout_service / geo_resolver / geo_tiering 在 archive/geo-map-2026-09-21/。
"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .factions import get_factions_data
from .graph import get_analyzed_range, get_graph_data
from .timeline import get_timeline_data
from .world_data import get_world_data

__all__ = [
    "get_graph_data",
    "get_timeline_data",
    "get_factions_data",
    "get_analyzed_range",
    "get_world_data",
]
