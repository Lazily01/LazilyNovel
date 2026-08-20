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
from .constants import CANVAS_HEIGHT, CANVAS_WIDTH
from .placement import _MOUNTAIN_ICONS, _WATER_ICONS

def _trace_river(
    sx: float, sy: float,
    elevation_fn,
    wiggle_gen,
    canvas_w: int, canvas_h: int,
    step: int = 20,
    max_steps: int = 200,
    is_land_fn=None,
) -> list[tuple[float, float]]:
    """Trace a single river path via gradient descent with lateral wiggle.

    If *is_land_fn* is provided, the river terminates when it leaves land
    (reaches the coastline / ocean).
    """
    path = [(sx, sy)]
    x, y = sx, sy
    for i in range(max_steps):
        cur_e = elevation_fn(x, y)
        best_x, best_y, best_e = x, y, cur_e
        for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1),
                        (-1, -1), (1, 1), (-1, 1), (1, -1)]:
            nx, ny = x + dx * step, y + dy * step
            if nx < 10 or nx > canvas_w - 10 or ny < 10 or ny > canvas_h - 10:
                continue
            e = elevation_fn(nx, ny)
            if e < best_e:
                best_x, best_y, best_e = nx, ny, e
        if best_x == x and best_y == y:
            break  # local minimum
        # Lateral wiggle perpendicular to flow direction
        fx, fy = best_x - x, best_y - y
        length = max(0.1, math.hypot(fx, fy))
        perp_x, perp_y = -fy / length, fx / length
        wiggle = wiggle_gen.noise2(best_x * 0.01, best_y * 0.01) * 15
        new_x = max(10, min(canvas_w - 10, best_x + wiggle * perp_x))
        new_y = max(10, min(canvas_h - 10, best_y + wiggle * perp_y))
        # Stop if next point is outside land (river reached ocean)
        if is_land_fn and not is_land_fn(new_x, new_y):
            break
        path.append((new_x, new_y))
        x, y = best_x, best_y  # gradient position (unwiggled) for next step
    return path


def generate_rivers(
    locations: list[dict],
    layout_data: list[dict],
    novel_id: str,
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
    land_mask_info: dict | None = None,
) -> list[dict]:
    """Generate river paths from high-elevation sources toward low areas.

    Returns list of ``{"points": [[x, y], ...], "width": float}`` dicts.
    Returns empty list when no water/mountain locations exist (AC-9).
    """
    from opensimplex import OpenSimplex

    # Build coord lookup from layout
    coords: dict[str, tuple[float, float]] = {}
    for item in layout_data:
        coords[item["name"]] = (item["x"], item["y"])

    # Classify locations by icon
    mountain_pts: list[tuple[float, float]] = []
    water_pts: list[tuple[float, float]] = []
    for loc in locations:
        name = loc.get("name", "")
        icon = loc.get("icon", "generic")
        pt = coords.get(name)
        if not pt:
            continue
        if icon in _MOUNTAIN_ICONS:
            mountain_pts.append(pt)
        elif icon in _WATER_ICONS:
            water_pts.append(pt)

    # AC-9: skip if no relevant terrain features
    if not mountain_pts and not water_pts:
        return []

    # Deterministic noise generators (offset from terrain seed)
    base_seed = hash(novel_id) % (2**31)
    elev_noise = OpenSimplex(seed=base_seed + 42)
    wiggle_noise = OpenSimplex(seed=base_seed + 99)

    # ── Elevation field ──
    def elevation_at(x: float, y: float) -> float:
        nx, ny = x / canvas_width, y / canvas_height
        # Base terrain: two-octave noise
        e = elev_noise.noise2(nx * 3, ny * 3) * 0.5 + 0.5
        e += elev_noise.noise2(nx * 7, ny * 7) * 0.15
        # Mountain attraction: raise elevation near mountains
        for mx, my in mountain_pts:
            d = math.hypot(x - mx, y - my)
            if d < 300:
                e += 0.35 * max(0, 1 - d / 300)
        # Water attraction: lower elevation near water bodies
        for wx, wy in water_pts:
            d = math.hypot(x - wx, y - wy)
            if d < 300:
                e -= 0.35 * max(0, 1 - d / 300)
        return e

    # ── Identify river sources ──
    sources: list[tuple[float, float]] = []
    if mountain_pts:
        for mx, my in mountain_pts:
            angle = elev_noise.noise2(mx * 0.1, my * 0.1) * math.pi
            sx = mx + 40 * math.cos(angle)
            sy = my + 40 * math.sin(angle)
            sx = max(30, min(canvas_width - 30, sx))
            sy = max(30, min(canvas_height - 30, sy))
            sources.append((sx, sy))
    else:
        # No mountains: sample highest-elevation points
        rng = np.random.default_rng(base_seed + 7)
        for _ in range(5):
            best, best_e = (canvas_width / 2, canvas_height / 2), -999.0
            for _ in range(30):
                cx = float(rng.uniform(50, canvas_width - 50))
                cy = float(rng.uniform(50, canvas_height - 50))
                e = elevation_at(cx, cy)
                if e > best_e:
                    best, best_e = (cx, cy), e
            sources.append(best)

    # Limit to 3-8 rivers
    sources = sources[:8]

    # ── Filter sources: only keep those on land ──
    if land_mask_info:
        _fmask = land_mask_info["_land_mask"]
        _fcs = land_mask_info["_cell_size"]
        _fh, _fw = _fmask.shape
        land_sources = []
        for sx, sy in sources:
            gi = int(round(sx / _fcs))
            gj = int(round(sy / _fcs))
            if 0 <= gj < _fh and 0 <= gi < _fw and _fmask[gj, gi]:
                land_sources.append((sx, sy))
        sources = land_sources

    # ── Build land check function from landmass mask ──
    is_land_fn = None
    if land_mask_info:
        _mask = land_mask_info["_land_mask"]
        _cs = land_mask_info["_cell_size"]
        _mh, _mw = _mask.shape

        def is_land_fn(x: float, y: float) -> bool:
            gi = int(round(x / _cs))
            gj = int(round(y / _cs))
            if 0 <= gj < _mh and 0 <= gi < _mw:
                return bool(_mask[gj, gi])
            return False

    # ── Trace rivers ──
    rivers: list[dict] = []
    for sx, sy in sources:
        path = _trace_river(
            sx, sy, elevation_at, wiggle_noise,
            canvas_width, canvas_height,
            is_land_fn=is_land_fn,
        )
        if len(path) < 5:
            continue
        width = min(5.0, max(1.5, len(path) / 20))
        rivers.append({
            "points": [[round(px, 1), round(py, 1)] for px, py in path],
            "width": round(width, 1),
        })

    return rivers


# ── Road network generation (Delaunay MST) ──────────────────────
