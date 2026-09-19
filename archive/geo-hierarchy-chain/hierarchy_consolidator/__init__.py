# ─────────────────────────────────────────────────────────────────────────────
# ⚠️ ADR-0002 冻结区（2026-09-03 决策 · 09-04 修订口径）
# 本模块封版：不新增功能、不做重构（影响使用的 bug 照常修）。
# 范围与解冻条件 → docs/adr/ADR-0002-freeze-geo-map-subsystem.md
# 归档方案（A 档，**尚未执行**）→ docs/reviews/10-geo-archive-impact-inventory.md
# ─────────────────────────────────────────────────────────────────────────────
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
