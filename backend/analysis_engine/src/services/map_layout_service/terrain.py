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
from .solver import _BIOME_COLORS, _DEFAULT_BIOME

def _biome_for_type(loc_type: str) -> tuple[int, int, int]:
    for keywords, color in _BIOME_COLORS:
        for kw in keywords:
            if kw in loc_type:
                return color
    return _DEFAULT_BIOME


# ── Whittaker biome matrix (elevation × moisture → color) ────────────
# 5×5 grid, rows = elevation (0.0 → 1.0), cols = moisture (0.0 → 1.0)
_WHITTAKER_GRID: list[list[tuple[int, int, int]]] = [
    # Warm parchment palette: center values are neutral/warm,
    # green/teal only appears at high moisture (near water/garden locations).
    # e=0.0  (lowland): warm sand → warm → olive → green → teal
    [(215, 200, 160), (200, 195, 150), (165, 180, 125), (120, 160, 95), (100, 148, 120)],
    # e=0.25: warm tan → sandy → light olive → forest → wetland
    [(210, 198, 158), (198, 192, 148), (170, 180, 130), (130, 162, 100), (108, 145, 118)],
    # e=0.5:  parchment → neutral → subtle olive → moderate → green-gray
    [(205, 195, 160), (195, 190, 152), (180, 182, 140), (150, 170, 115), (125, 152, 112)],
    # e=0.75: cool parchment → gray-warm → gray → dark olive → dark
    [(188, 180, 158), (175, 168, 150), (158, 160, 135), (130, 145, 110), (108, 128, 100)],
    # e=1.0  (peak): bright / snow
    [(240, 238, 230), (238, 235, 228), (235, 233, 225), (232, 230, 222), (228, 226, 220)],
]


def _biome_color_at(elevation: float, moisture: float) -> tuple[int, int, int]:
    """Whittaker matrix lookup with bilinear interpolation for smooth biome transitions."""
    e = max(0.0, min(1.0, elevation)) * 4  # scale to grid range 0-4
    m = max(0.0, min(1.0, moisture)) * 4
    ei = min(3, int(e))
    mi = min(3, int(m))
    ef = e - ei  # fractional part
    mf = m - mi
    c00 = _WHITTAKER_GRID[ei][mi]
    c01 = _WHITTAKER_GRID[ei][mi + 1]
    c10 = _WHITTAKER_GRID[ei + 1][mi]
    c11 = _WHITTAKER_GRID[ei + 1][mi + 1]
    r = int(c00[0] * (1 - ef) * (1 - mf) + c01[0] * (1 - ef) * mf +
            c10[0] * ef * (1 - mf) + c11[0] * ef * mf)
    g = int(c00[1] * (1 - ef) * (1 - mf) + c01[1] * (1 - ef) * mf +
            c10[1] * ef * (1 - mf) + c11[1] * ef * mf)
    b = int(c00[2] * (1 - ef) * (1 - mf) + c01[2] * (1 - ef) * mf +
            c10[2] * ef * (1 - mf) + c11[2] * ef * mf)
    return (r, g, b)


def _elevation_at_img(
    px: float, py: float, noise_gen, img_w: int, img_h: int,
    mountain_pts: list[tuple[float, float]],
    water_pts: list[tuple[float, float]],
) -> float:
    """Compute elevation at image-space coordinates. Returns 0-1."""
    nx, ny = px / img_w, py / img_h
    e = noise_gen.noise2(nx * 3, ny * 3) * 0.5 + 0.5
    e += noise_gen.noise2(nx * 7, ny * 7) * 0.15
    radius = max(img_w, img_h) * 0.15
    for mx, my in mountain_pts:
        d = math.hypot(px - mx, py - my)
        if d < radius:
            e += 0.25 * (1 - d / radius)
    for wx, wy in water_pts:
        d = math.hypot(px - wx, py - wy)
        if d < radius:
            e -= 0.2 * (1 - d / radius)
    return max(0.0, min(1.0, e))


def _moisture_at_img(
    px: float, py: float, moisture_gen, img_w: int, img_h: int,
    mountain_pts: list[tuple[float, float]],
    water_pts: list[tuple[float, float]],
) -> float:
    """Compute moisture at image-space coordinates. Returns 0-1."""
    nx, ny = px / img_w, py / img_h
    m = moisture_gen.noise2(nx * 3, ny * 3) * 0.5 + 0.5
    m += moisture_gen.noise2(nx * 6, ny * 6) * 0.15
    w_radius = max(img_w, img_h) * 0.15
    for wx, wy in water_pts:
        d = math.hypot(px - wx, py - wy)
        if d < w_radius:
            m += 0.3 * (1 - d / w_radius)
    m_radius = max(img_w, img_h) * 0.12
    for mx, my in mountain_pts:
        d = math.hypot(px - mx, py - my)
        if d < m_radius:
            m -= 0.15 * (1 - d / m_radius)
    return max(0.0, min(1.0, m))


def _lloyd_relax(
    points: np.ndarray, w: int, h: int,
    n_fixed: int = 0, iterations: int = 2, max_shift: float = 30.0,
) -> np.ndarray:
    """Lloyd relaxation. First n_fixed points are clamped to ±max_shift total movement."""
    pts = points.copy()
    original_fixed = points[:n_fixed].copy()
    for _ in range(iterations):
        vor = Voronoi(pts)
        for i, region_idx in enumerate(vor.point_region):
            region = vor.regions[region_idx]
            if -1 in region or len(region) == 0:
                continue
            verts = vor.vertices[region]
            centroid = verts.mean(axis=0)
            if i < n_fixed:
                total_delta = centroid - original_fixed[i]
                total_delta = np.clip(total_delta, -max_shift, max_shift)
                pts[i] = original_fixed[i] + total_delta
            else:
                pts[i] = centroid
    return np.clip(pts, [10, 10], [w - 10, h - 10])


def generate_terrain(
    locations: list[dict],
    layout: dict[str, tuple[float, float]],
    novel_id: str,
    size: int = 1024,
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
) -> str | None:
    """Generate a terrain PNG using continuous simplex noise fields.

    Instead of Voronoi cells (geometric, hard edges), this uses continuous
    elevation + moisture noise fields → Whittaker biome color lookup for
    every pixel. Location types bias the fields (mountains raise elevation,
    water boosts moisture) so terrain naturally reflects the story geography.

    Final image is Gaussian-blurred for smooth, painterly transitions.
    """
    try:
        from PIL import Image
        from opensimplex import OpenSimplex
    except ImportError:
        logger.warning("Pillow or opensimplex not installed, skipping terrain generation")
        return None

    if len(layout) < 2:
        return None

    # ── Image dimensions (preserve canvas 16:9 aspect) ──
    aspect = canvas_width / max(canvas_height, 1)
    if aspect >= 1:
        img_w = size
        img_h = max(1, int(size / aspect))
    else:
        img_h = size
        img_w = max(1, int(size * aspect))

    scale_x = img_w / canvas_width
    scale_y = img_h / canvas_height

    # ── Classify location influence points ──
    # v0.67.1: Use name SUFFIX matching (endswith) instead of substring (in)
    # to avoid false positives like 水帘洞→water, 城池→water, 南海普陀山→water.
    # Type and icon still use substring matching (they are more reliable).
    _MOUNTAIN_SUFFIXES = ("山", "峰", "岭", "崖", "岩", "丘")
    _WATER_SUFFIXES = ("河", "湖", "海", "泉", "潭", "溪", "江", "洋")
    _FOREST_SUFFIXES = ("林", "苑", "圃")
    # These are checked against type+icon only (not name) to avoid false positives
    _WATER_TYPE_KW = ("河", "湖", "海", "泉", "潭", "溪", "池", "港", "江", "洋", "水")

    mountain_pts: list[tuple[float, float]] = []
    water_pts: list[tuple[float, float]] = []
    forest_pts: list[tuple[float, float]] = []

    for loc in locations:
        name = loc["name"]
        if name not in layout:
            continue
        x, y = layout[name]
        px = x * scale_x
        py = (canvas_height - y) * scale_y
        loc_type = loc.get("type", "")
        icon = loc.get("icon", "")
        type_icon = loc_type + icon
        # Mountain: name ends with mountain suffix OR type/icon says mountain
        if any(name.endswith(s) for s in _MOUNTAIN_SUFFIXES) or icon == "mountain" or \
           any(k in type_icon for k in _MOUNTAIN_SUFFIXES):
            mountain_pts.append((px, py))
        # Water: name ends with water suffix OR type/icon says water
        # (NOT substring match on name — avoids 水帘洞, 城池, etc.)
        if any(name.endswith(s) for s in _WATER_SUFFIXES) or icon in ("water", "island") or \
           any(k in type_icon for k in _WATER_TYPE_KW):
            water_pts.append((px, py))
        # Forest: name ends with forest suffix OR type/icon says forest
        if any(name.endswith(s) for s in _FOREST_SUFFIXES) or icon == "forest" or \
           any(k in type_icon for k in _FOREST_SUFFIXES):
            forest_pts.append((px, py))

    # ── Noise generators ──
    seed_base = hash(novel_id) % (2**31)
    elev_noise = OpenSimplex(seed=seed_base)
    moist_noise = OpenSimplex(seed=seed_base + 9973)
    detail_noise = OpenSimplex(seed=seed_base + 19937)
    paper_noise = OpenSimplex(seed=seed_base + 31337)

    # ── Sparse-sample + upsample helper ──
    from scipy.ndimage import zoom, gaussian_filter

    def _sparse_noise(gen, freq: float, step: int = 4) -> np.ndarray:
        """Sample noise at sparse grid, then bilinear upsample."""
        rows_s = range(0, img_h, step)
        cols_s = range(0, img_w, step)
        sparse = np.zeros((len(list(rows_s)), len(list(cols_s))), dtype=np.float64)
        for ri, row in enumerate(range(0, img_h, step)):
            for ci, col in enumerate(range(0, img_w, step)):
                sparse[ri, ci] = gen.noise2(col * freq, row * freq)
        zy = img_h / max(sparse.shape[0], 1)
        zx = img_w / max(sparse.shape[1], 1)
        return zoom(sparse, (zy, zx), order=1)[:img_h, :img_w]

    # ── Continuous elevation field (multi-octave) ──
    elev = (
        _sparse_noise(elev_noise, 0.004, step=4) * 0.50     # large-scale terrain
        + _sparse_noise(elev_noise, 0.012, step=4) * 0.30   # medium detail
        + _sparse_noise(elev_noise, 0.035, step=8) * 0.20   # fine detail
    )
    elev = elev * 0.5 + 0.38  # bias toward lowland (warm tones) by default

    # Location influence on elevation
    influence_r = max(img_w, img_h) * 0.18
    ys_grid, xs_grid = np.mgrid[0:img_h, 0:img_w].astype(np.float64)

    for mx, my in mountain_pts:
        dist = np.sqrt((xs_grid - mx) ** 2 + (ys_grid - my) ** 2)
        mask = dist < influence_r
        elev[mask] += 0.25 * (1.0 - dist[mask] / influence_r)

    for wx, wy in water_pts:
        dist = np.sqrt((xs_grid - wx) ** 2 + (ys_grid - wy) ** 2)
        mask = dist < influence_r
        elev[mask] -= 0.20 * (1.0 - dist[mask] / influence_r)

    elev = np.clip(elev, 0.0, 1.0)

    # ── Continuous moisture field (multi-octave) ──
    moist = (
        _sparse_noise(moist_noise, 0.005, step=4) * 0.50
        + _sparse_noise(moist_noise, 0.015, step=4) * 0.30
        + _sparse_noise(moist_noise, 0.04, step=8) * 0.20
    )
    moist = moist * 0.5 + 0.30  # bias toward dry (warm parchment tones) by default

    water_r = max(img_w, img_h) * 0.22
    for wx, wy in water_pts:
        dist = np.sqrt((xs_grid - wx) ** 2 + (ys_grid - wy) ** 2)
        mask = dist < water_r
        moist[mask] += 0.35 * (1.0 - dist[mask] / water_r)

    forest_r = max(img_w, img_h) * 0.15
    for fx, fy in forest_pts:
        dist = np.sqrt((xs_grid - fx) ** 2 + (ys_grid - fy) ** 2)
        mask = dist < forest_r
        moist[mask] += 0.20 * (1.0 - dist[mask] / forest_r)

    mtn_r = max(img_w, img_h) * 0.14
    for mx, my in mountain_pts:
        dist = np.sqrt((xs_grid - mx) ** 2 + (ys_grid - my) ** 2)
        mask = dist < mtn_r
        moist[mask] -= 0.12 * (1.0 - dist[mask] / mtn_r)

    moist = np.clip(moist, 0.0, 1.0)

    # ── Per-pixel Whittaker color lookup ──
    # Vectorized: scale to grid indices and bilinear interpolate
    e_idx = np.clip(elev * 4.0, 0.0, 4.0)
    m_idx = np.clip(moist * 4.0, 0.0, 4.0)
    ei = np.clip(np.floor(e_idx).astype(np.int32), 0, 3)
    mi = np.clip(np.floor(m_idx).astype(np.int32), 0, 3)
    ef = e_idx - ei.astype(np.float64)
    mf = m_idx - mi.astype(np.float64)

    # Build grid lookup array
    grid_arr = np.array(_WHITTAKER_GRID, dtype=np.float64)  # (5, 5, 3)
    c00 = grid_arr[ei, mi]          # (H, W, 3)
    c01 = grid_arr[ei, mi + 1]
    c10 = grid_arr[ei + 1, mi]
    c11 = grid_arr[ei + 1, mi + 1]

    ef3 = ef[:, :, np.newaxis]
    mf3 = mf[:, :, np.newaxis]
    rgb = (
        c00 * (1 - ef3) * (1 - mf3)
        + c01 * (1 - ef3) * mf3
        + c10 * ef3 * (1 - mf3)
        + c11 * ef3 * mf3
    )

    # ── Color variation noise for visual depth ──
    variation = (
        _sparse_noise(detail_noise, 0.01, step=2) * 0.5
        + _sparse_noise(detail_noise, 0.03, step=4) * 0.3
        + _sparse_noise(detail_noise, 0.08, step=8) * 0.2
    )
    rgb = rgb + variation[:, :, np.newaxis] * 30  # ±15 color variation

    # ── Paper grain texture ──
    paper = _sparse_noise(paper_noise, 0.12, step=4)
    rgb = rgb + paper[:, :, np.newaxis] * 12  # ±6 grain

    rgb = np.clip(rgb, 0, 255).astype(np.uint8)

    # ── Gaussian blur for smooth, painterly transitions ──
    for ch in range(3):
        rgb[:, :, ch] = gaussian_filter(rgb[:, :, ch].astype(np.float64), sigma=4).astype(np.uint8)

    # ── Save ──
    img = Image.fromarray(rgb, "RGB")
    maps_dir = DATA_DIR / "maps" / novel_id
    maps_dir.mkdir(parents=True, exist_ok=True)
    out_path = maps_dir / "terrain.png"
    img.save(str(out_path), "PNG")
    logger.info("Terrain image saved: %s (%dx%d)", out_path, img_w, img_h)
    return str(out_path)


# ── Layout caching helpers ─────────────────────────


# Bump this when solver algorithm changes to invalidate layout cache
_LAYOUT_VERSION = 10
