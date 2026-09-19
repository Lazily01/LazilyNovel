# ─────────────────────────────────────────────────────────────────────────────
# ⚠️ ADR-0002 冻结区（2026-09-03 决策 · 09-04 修订口径）
# 本模块封版：不新增功能、不做重构（影响使用的 bug 照常修）。
# 范围与解冻条件 → docs/adr/ADR-0002-freeze-geo-map-subsystem.md
# 归档方案（A 档，**尚未执行**）→ docs/reviews/10-geo-archive-impact-inventory.md
# ─────────────────────────────────────────────────────────────────────────────
"""Geographic Agent Skills — composable hierarchy analysis pipeline."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.services.geo_skills.snapshot import (
    HierarchyMetrics,
    HierarchySnapshot,
    SkillResult,
)
from src.services.geo_skills.base import GeoSkill
from src.services.geo_skills.snapshot_store import SnapshotStore

__all__ = [
    "GeoSkill",
    "HierarchyMetrics",
    "HierarchySnapshot",
    "SkillResult",
    "SnapshotStore",
]
