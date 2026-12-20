"""实体聚合服务：自 entity_aggregator.py 纯重构拆分，公共导入路径不变。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .cache import invalidate_cache
from .chapter_facts import _load_chapter_facts
from .edit_markers import _apply_edit_markers
from .entity_list import get_all_entities
from .item import aggregate_item
from .location import aggregate_location
from .org import aggregate_org
from .person import aggregate_person

__all__ = [
    "_load_chapter_facts", "aggregate_person", "aggregate_location",
    "aggregate_item", "aggregate_org", "get_all_entities",
    "invalidate_cache", "_apply_edit_markers",
]
