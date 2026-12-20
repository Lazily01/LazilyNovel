# ─────────────────────────────────────────────────────────────────────────────
# ⚠️ ADR-0002 冻结区（2026-09-03 决策 · 09-04 修订口径）
# 本模块封版：不新增功能、不做重构（影响使用的 bug 照常修）。
# 范围与解冻条件 → docs/adr/ADR-0002-freeze-geo-map-subsystem.md
# 归档方案（A 档，**尚未执行**）→ docs/reviews/10-geo-archive-impact-inventory.md
# ─────────────────────────────────────────────────────────────────────────────
"""GeoResolver 包：自 geo_resolver.py 纯重构拆分，公共导入路径不变。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .constants import _ADMIN_CODES, _FANTASY_GENRES, _GEO_SUFFIXES, _NON_GEO_PATTERNS, _NOTABLE_FEATURE_CODES
from .datasets import DATASET_CN, DATASET_REGISTRY, DATASET_WORLD, GeoDatasetConfig
from .geo_entry import GeoEntry
from .helpers import _FEATURE_RANK, _feature_rank, _has_cjk, _haversine_km, _is_cjk_only, _pick_best_entry
from .placement import place_unresolved_geo_coords
from .resolver import GeoResolver
from .scoping import auto_resolve, detect_geo_scope
from .supplements import _SUPPLEMENT_CN, _SUPPLEMENT_GEO
from .zh_alias import _load_zh_alias_index, _resolve_from_zh_alias

__all__ = [
    "GeoDatasetConfig", "DATASET_CN", "DATASET_WORLD", "DATASET_REGISTRY",
    "GeoEntry", "GeoResolver", "detect_geo_scope", "auto_resolve",
    "place_unresolved_geo_coords",
    "_SUPPLEMENT_GEO", "_SUPPLEMENT_CN",
    "_GEO_SUFFIXES", "_ADMIN_CODES", "_NOTABLE_FEATURE_CODES", "_FANTASY_GENRES",
    "_NON_GEO_PATTERNS", "_FEATURE_RANK", "_feature_rank", "_haversine_km",
    "_has_cjk", "_is_cjk_only", "_pick_best_entry",
    "_load_zh_alias_index", "_resolve_from_zh_alias",
]
