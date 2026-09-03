"""Visualization data aggregation from ChapterFacts.

Provides data for 4 views: graph, map, timeline, factions.
All functions accept chapter_start/chapter_end to filter by range.
"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .factions import get_factions_data
from .graph import get_analyzed_range, get_graph_data
from .layout import invalidate_layout_cache, save_user_override
from .map import _map_cache, get_map_data
from .timeline import get_timeline_data

__all__ = [
    "get_graph_data",
    "get_map_data",
    "get_timeline_data",
    "get_factions_data",
    "get_analyzed_range",
    "save_user_override",
    "invalidate_layout_cache",
]
