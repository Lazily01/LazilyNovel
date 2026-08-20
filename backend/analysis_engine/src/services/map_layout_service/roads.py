from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from pathlib import Path

import numpy as np
from scipy.optimize import differential_evolution
from scipy.spatial import Delaunay, Voronoi

from src.infra.config import DATA_DIR

logger = logging.getLogger(__name__)

def generate_roads(
    locations: list[dict],
    layout_data: list[dict],
    land_mask_info: dict | None = None,
) -> list[dict]:
    """Generate road network via Delaunay triangulation → MST filtering.

    Returns list of road segments: [{"from": name, "to": name, "points": [[x,y],...]}]
    Roads follow the MST (minimum spanning tree) of the Delaunay graph,
    producing a connected network without redundant paths.
    """
    layout_map = {item["name"]: item for item in layout_data}

    # Score locations: higher mention count + lower level = more important
    scored: list[tuple[float, dict]] = []
    for loc in locations:
        item = layout_map.get(loc["name"])
        if not item or "x" not in item or "y" not in item:
            continue
        # Skip ocean/sea locations — no roads on water
        loc_type = (loc.get("type") or "").lower()
        icon = (loc.get("icon") or "").lower()
        if "海" in loc_type or "洋" in loc_type or icon in ("water", "ocean"):
            continue
        score = loc.get("mention_count", 1) + (5 - loc.get("level", 3)) * 10
        scored.append((score, loc))

    # Limit road network to top 150 locations for performance
    # (Delaunay + MST on thousands of points is too slow for roughjs rendering)
    _MAX_ROAD_LOCATIONS = 150
    if len(scored) > _MAX_ROAD_LOCATIONS:
        scored.sort(key=lambda x: -x[0])
        scored = scored[:_MAX_ROAD_LOCATIONS]

    points = []
    names = []
    for _, loc in scored:
        item = layout_map[loc["name"]]
        points.append((item["x"], item["y"]))
        names.append(loc["name"])

    if len(points) < 3:
        return []

    pts = np.array(points)
    tri = Delaunay(pts)

    # Build adjacency with distances
    edges: dict[tuple[int, int], float] = {}
    for simplex in tri.simplices:
        for i in range(3):
            a, b = int(simplex[i]), int(simplex[(i + 1) % 3])
            key = (min(a, b), max(a, b))
            if key not in edges:
                edges[key] = float(np.linalg.norm(pts[a] - pts[b]))

    # Kruskal's MST
    parent = list(range(len(pts)))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> bool:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[ra] = rb
            return True
        return False

    # Build water-crossing check using land_mask
    _land_mask = None
    _cell_sz = 8.0
    if land_mask_info:
        _land_mask = land_mask_info.get("_land_mask")
        _cell_sz = land_mask_info.get("_cell_size", 8.0)

    # Compute max road length: median NN distance × 4 — roads longer than this
    # almost certainly cross water or connect distant unrelated locations
    nn_dists_road = np.linalg.norm(pts[np.newaxis] - pts[:, np.newaxis], axis=2)
    np.fill_diagonal(nn_dists_road, np.inf)
    median_nn_road = float(np.median(nn_dists_road.min(axis=1)))
    max_road_dist = median_nn_road * 4.0

    def _crosses_water(ax: float, ay: float, bx: float, by: float) -> bool:
        """Check if a road segment crosses water by dense sampling along it."""
        if _land_mask is None:
            return False
        grid_h, grid_w = _land_mask.shape
        # Adaptive sampling: 1 sample per 8px (= cell_size), min 8 samples
        seg_len = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2)
        n_samples = max(8, int(seg_len / _cell_sz))
        for i in range(1, n_samples):
            t = i / n_samples
            sx = ax + t * (bx - ax)
            sy = ay + t * (by - ay)
            gx = int(round(sx / _cell_sz))
            gy = int(round(sy / _cell_sz))
            if 0 <= gy < grid_h and 0 <= gx < grid_w:
                if not _land_mask[gy, gx]:
                    return True
        return False

    # Pre-filter: remove long edges and water-crossing edges before MST
    land_edges: dict[tuple[int, int], float] = {}
    for key, dist in edges.items():
        if dist > max_road_dist:
            continue  # too long → skip
        a, b = key
        if not _crosses_water(pts[a][0], pts[a][1], pts[b][0], pts[b][1]):
            land_edges[key] = dist

    roads = []
    for (a, b), dist in sorted(land_edges.items(), key=lambda x: x[1]):
        if _union(a, b):
            roads.append({
                "from": names[a],
                "to": names[b],
                "points": [
                    [round(pts[a][0], 1), round(pts[a][1], 1)],
                    [round(pts[b][0], 1), round(pts[b][1], 1)],
                ],
            })

    return roads


# ── Landmass generation (distance field + contour tracing) ─────────

# Tier weight: higher-tier locations have larger "territory"
_TIER_WEIGHT: dict[str, float] = {
    "continent": 3.0, "kingdom": 2.5, "region": 2.0,
    "city": 1.5, "site": 1.0, "building": 0.8,
}

# Water-type detection patterns (Chinese)
# Only oceans/seas create coastline gaps; rivers/springs flow through land
_OCEAN_TYPE_KEYWORDS = ("海", "洋")          # 海/洋 → strong distance amplification
_OCEAN_TYPE_EXCLUDE = ("海榴", "海棠", "海市")  # false positives (place names)
_ISLAND_TYPE_KEYWORDS = ("岛",)
