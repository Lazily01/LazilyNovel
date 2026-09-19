# ─────────────────────────────────────────────────────────────────────────────
# ⚠️ ADR-0002 冻结区（2026-09-03 决策 · 09-04 修订口径）
# 本模块封版：不新增功能、不做重构（影响使用的 bug 照常修）。
# 范围与解冻条件 → docs/adr/ADR-0002-freeze-geo-map-subsystem.md
# 归档方案（A 档，**尚未执行**）→ docs/reviews/10-geo-archive-impact-inventory.md
# ─────────────────────────────────────────────────────────────────────────────
"""世界结构 Agent 包:对外导入路径与原单文件模块完全一致。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import (
    TIER_ORDER,
    _NAME_SUFFIX_TIER,
    _get_suffix_rank,
    _find_common_parent,
    _REALM_LAYER_KEYWORDS,
    _CELESTIAL_KEYWORDS,
    _UNDERWORLD_KEYWORDS,
    _INSTANCE_NAME_KEYWORDS,
    _INSTANCE_TYPE_KEYWORDS,
)
from .agent import WorldStructureAgent
