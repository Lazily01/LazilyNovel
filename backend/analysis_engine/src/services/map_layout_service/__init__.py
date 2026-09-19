# ─────────────────────────────────────────────────────────────────────────────
# ⚠️ ADR-0002 冻结区（2026-09-03 决策 · 09-04 修订口径）
# 本模块封版：不新增功能、不做重构（影响使用的 bug 照常修）。
# 范围与解冻条件 → docs/adr/ADR-0002-freeze-geo-map-subsystem.md
# 归档方案（A 档，**尚未执行**）→ docs/reviews/10-geo-archive-impact-inventory.md
# ─────────────────────────────────────────────────────────────────────────────
"""Map layout engine: constraint-based coordinate solver + terrain generation.

Uses scipy.optimize.differential_evolution to find (x, y) coordinates for each
location that satisfy spatial constraints extracted from the novel text.
Falls back to hierarchical circular layout when constraints are insufficient.

Key features:
- Voronoi region layout: regions are tessellated using Lloyd-relaxed Voronoi
  cells based on cardinal direction seed points.
- Uniform spread energy: repulsion term prevents clustering while allowing
  2D distribution within regions.
- Non-geographic location handling: celestial/underworld locations placed in
  dedicated zones outside the main geographic map area.
- Chapter-proximity placement: remaining locations placed near co-chapter
  neighbors with isotropic circular scatter.
"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .constants import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    SPATIAL_SCALE_CANVAS,
)
from .constraints import _detect_and_remove_conflicts, _detect_narrative_axis, parse_distance
from .landmasses import generate_landmasses
from .placement import compute_chapter_hash, layout_to_list, place_unresolved_near_neighbors
from .regions import (
    _layout_regions,
    _solve_overworld_by_region,
    compute_layered_layout,
    generate_voronoi_boundaries,
)
from .rivers import generate_rivers
from .roads import generate_roads
from .solver import ConstraintSolver
from .terrain import generate_terrain

__all__ = [
    "CANVAS_HEIGHT",
    "CANVAS_WIDTH",
    "SPATIAL_SCALE_CANVAS",
    "ConstraintSolver",
    "_layout_regions",
    "_solve_overworld_by_region",
    "compute_chapter_hash",
    "compute_layered_layout",
    "generate_landmasses",
    "generate_rivers",
    "generate_roads",
    "generate_terrain",
    "generate_voronoi_boundaries",
    "layout_to_list",
    "parse_distance",
    "place_unresolved_near_neighbors",
]
