"""Hierarchy consolidation: Chinese-geography-aware location hierarchy fixes.

Public surface mirrors the former hierarchy_consolidator.py module.
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .consolidate import consolidate_hierarchy
from .helpers import (
    _get_roots,
    _is_foreign_novel,
    _is_geographic_name,
    _is_sub_location_name,
    _parse_compound_name,
    _parse_location_suffix,
    _parse_variant_name,
    _safe_set_parent,
    _tiered_catchall,
    _would_create_cycle,
)

__all__ = [
    "consolidate_hierarchy",
    "_is_sub_location_name",
    "_get_roots",
    "_is_foreign_novel",
    "_is_geographic_name",
    "_parse_compound_name",
    "_parse_location_suffix",
    "_parse_variant_name",
    "_safe_set_parent",
    "_tiered_catchall",
    "_would_create_cycle",
]
