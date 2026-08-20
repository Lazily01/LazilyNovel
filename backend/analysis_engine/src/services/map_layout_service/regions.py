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
from .terrain import _lloyd_relax as _terrain_lloyd_relax
from .constants import CANVAS_HEIGHT, CANVAS_WIDTH, SPATIAL_SCALE_CANVAS, _REGION_COLORS, _REGION_COLOR_FALLBACK
from .placement import layout_to_list
from .solver import ConstraintSolver

def _compute_region_seeds(
    regions: list[dict],
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
) -> list[tuple[float, float]]:
    """Compute Voronoi seed points for regions based on cardinal direction hints.

    Each region gets a seed point biased towards its cardinal_direction.
    Multiple regions sharing the same direction are spread within that sector.

    Returns list of (x, y) seed points in the same order as *regions*.
    """
    _DIR_BASE: dict[str, tuple[float, float]] = {
        "east":   (0.75, 0.50),
        "west":   (0.25, 0.50),
        "north":  (0.50, 0.25),   # top of canvas (small Y in SVG)
        "south":  (0.50, 0.75),   # bottom of canvas (large Y in SVG)
        "center": (0.50, 0.50),
    }

    margin_x = canvas_width * 0.08
    margin_y = canvas_height * 0.08
    usable_w = canvas_width - 2 * margin_x
    usable_h = canvas_height - 2 * margin_y

    # Group indices by direction
    dir_groups: dict[str, list[int]] = {}
    for i, r in enumerate(regions):
        d = r.get("cardinal_direction") or "center"
        if d not in _DIR_BASE:
            d = "center"
        dir_groups.setdefault(d, []).append(i)

    seeds: list[tuple[float, float]] = [(0.0, 0.0)] * len(regions)

    for direction, indices in dir_groups.items():
        bx, by = _DIR_BASE[direction]
        n = len(indices)
        if n == 1:
            seeds[indices[0]] = (margin_x + bx * usable_w, margin_y + by * usable_h)
        else:
            # Spread seeds in a small arc around the base point
            spread = 0.18  # arc radius in normalized coords
            for k, idx in enumerate(indices):
                angle = 2 * math.pi * k / n
                ox = bx + spread * math.cos(angle)
                oy = by + spread * math.sin(angle)
                # Clamp to [0.05, 0.95] normalized
                ox = max(0.05, min(0.95, ox))
                oy = max(0.05, min(0.95, oy))
                seeds[idx] = (margin_x + ox * usable_w, margin_y + oy * usable_h)

    return seeds


def _lloyd_relax(
    seeds: list[tuple[float, float]],
    canvas_width: int,
    canvas_height: int,
    iterations: int = 2,
) -> list[tuple[float, float]]:
    """Apply Lloyd relaxation to make Voronoi cells more uniform.

    Moves each seed towards the centroid of its Voronoi cell, clipped to canvas.
    """
    if len(seeds) < 2:
        return seeds

    pts = np.array(seeds, dtype=np.float64)
    cw = float(canvas_width)
    ch = float(canvas_height)

    for _ in range(iterations):
        # Mirror points across boundaries for bounded Voronoi
        mirrored = np.vstack([
            pts,
            np.column_stack([-pts[:, 0], pts[:, 1]]),
            np.column_stack([2 * cw - pts[:, 0], pts[:, 1]]),
            np.column_stack([pts[:, 0], -pts[:, 1]]),
            np.column_stack([pts[:, 0], 2 * ch - pts[:, 1]]),
        ])
        vor = Voronoi(mirrored)

        new_pts = pts.copy()
        for i in range(len(pts)):
            region_idx = vor.point_region[i]
            region = vor.regions[region_idx]
            if not region or -1 in region:
                continue
            verts = np.array([vor.vertices[vi] for vi in region])
            # Clip vertices to canvas
            verts[:, 0] = np.clip(verts[:, 0], 0, cw)
            verts[:, 1] = np.clip(verts[:, 1], 0, ch)
            # Compute centroid
            new_pts[i] = verts.mean(axis=0)

        # Clamp to canvas with margin
        margin_x = cw * 0.05
        margin_y = ch * 0.05
        new_pts[:, 0] = np.clip(new_pts[:, 0], margin_x, cw - margin_x)
        new_pts[:, 1] = np.clip(new_pts[:, 1], margin_y, ch - margin_y)
        pts = new_pts

    return [(float(pts[i, 0]), float(pts[i, 1])) for i in range(len(seeds))]


def _layout_regions(
    regions: list[dict],
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
) -> dict[str, dict]:
    """Compute bounding boxes for world regions using Voronoi tessellation.

    Seeds are placed based on cardinal_direction hints, then Lloyd-relaxed
    for more uniform cell areas.  Each region's bounds come from its
    Voronoi cell's bounding box.

    Args:
        regions: list of dicts with at least "name" and optional "cardinal_direction".
        canvas_width: canvas width.
        canvas_height: canvas height.

    Returns:
        dict mapping region name to {"bounds": (x1, y1, x2, y2), "color": str}.
    """
    if not regions:
        return {}

    # Compute seed points and relax
    seeds = _compute_region_seeds(regions, canvas_width, canvas_height)
    seeds = _terrain_lloyd_relax(seeds, canvas_width, canvas_height, iterations=2)

    cw = float(canvas_width)
    ch = float(canvas_height)
    margin_x = canvas_width * 0.07
    margin_y = canvas_height * 0.07

    if len(regions) == 1:
        # Single region → full canvas
        direction = regions[0].get("cardinal_direction") or "center"
        color = _REGION_COLORS.get(direction, _REGION_COLOR_FALLBACK)
        return {
            regions[0]["name"]: {
                "bounds": (margin_x, margin_y, cw - margin_x, ch - margin_y),
                "color": color,
            }
        }

    # Build Voronoi with mirror points
    pts = np.array(seeds, dtype=np.float64)
    n_orig = len(pts)
    mirrored = np.vstack([
        pts,
        np.column_stack([-pts[:, 0], pts[:, 1]]),
        np.column_stack([2 * cw - pts[:, 0], pts[:, 1]]),
        np.column_stack([pts[:, 0], -pts[:, 1]]),
        np.column_stack([pts[:, 0], 2 * ch - pts[:, 1]]),
    ])
    vor = Voronoi(mirrored)

    result: dict[str, dict] = {}
    for i, r in enumerate(regions):
        direction = r.get("cardinal_direction") or "center"
        color = _REGION_COLORS.get(direction, _REGION_COLOR_FALLBACK)

        region_idx = vor.point_region[i]
        region = vor.regions[region_idx]

        if not region or -1 in region:
            # Fallback: box around seed
            sx, sy = seeds[i]
            half_w = cw * 0.15
            half_h = ch * 0.15
            result[r["name"]] = {
                "bounds": (
                    max(margin_x, sx - half_w),
                    max(margin_y, sy - half_h),
                    min(cw - margin_x, sx + half_w),
                    min(ch - margin_y, sy + half_h),
                ),
                "color": color,
            }
            continue

        verts = np.array([vor.vertices[vi] for vi in region])
        # Clip to canvas with margin so locations don't land at the very edge
        verts[:, 0] = np.clip(verts[:, 0], margin_x, cw - margin_x)
        verts[:, 1] = np.clip(verts[:, 1], margin_y, ch - margin_y)
        x1, y1 = float(verts[:, 0].min()), float(verts[:, 1].min())
        x2, y2 = float(verts[:, 0].max()), float(verts[:, 1].max())

        # Ensure minimum size
        min_size_x = cw * 0.08
        min_size_y = ch * 0.08
        if x2 - x1 < min_size_x:
            cx = (x1 + x2) / 2
            x1, x2 = cx - min_size_x / 2, cx + min_size_x / 2
        if y2 - y1 < min_size_y:
            cy = (y1 + y2) / 2
            y1, y2 = cy - min_size_y / 2, cy + min_size_y / 2

        result[r["name"]] = {
            "bounds": (round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)),
            "color": color,
        }

    return result


# ── Voronoi boundary generation ──────────────────


def _clip_polygon_to_canvas(
    polygon: list[tuple[float, float]],
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
) -> list[tuple[float, float]]:
    """Clip a polygon to the [0, canvas_width] x [0, canvas_height] rectangle using Sutherland-Hodgman."""

    def _inside(p: tuple[float, float], edge_start: tuple[float, float], edge_end: tuple[float, float]) -> bool:
        return (edge_end[0] - edge_start[0]) * (p[1] - edge_start[1]) - \
               (edge_end[1] - edge_start[1]) * (p[0] - edge_start[0]) >= 0

    def _intersect(
        p1: tuple[float, float], p2: tuple[float, float],
        e1: tuple[float, float], e2: tuple[float, float],
    ) -> tuple[float, float]:
        x1, y1 = p1
        x2, y2 = p2
        x3, y3 = e1
        x4, y4 = e2
        denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(denom) < 1e-10:
            return p2
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

    cw = float(canvas_width)
    ch = float(canvas_height)
    # Proper CCW clip rectangle edges
    clip_edges = [
        ((0.0, 0.0), (cw, 0.0)),    # bottom: left→right
        ((cw, 0.0), (cw, ch)),      # right: bottom→top
        ((cw, ch), (0.0, ch)),      # top: right→left
        ((0.0, ch), (0.0, 0.0)),    # left: top→bottom
    ]

    output = list(polygon)
    for e_start, e_end in clip_edges:
        if not output:
            break
        inp = output
        output = []
        for i in range(len(inp)):
            current = inp[i]
            prev = inp[i - 1]
            curr_in = _inside(current, e_start, e_end)
            prev_in = _inside(prev, e_start, e_end)
            if curr_in:
                if not prev_in:
                    output.append(_intersect(prev, current, e_start, e_end))
                output.append(current)
            elif prev_in:
                output.append(_intersect(prev, current, e_start, e_end))

    return output


def _distort_polygon_edges(
    polygon: list[tuple[float, float]],
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
    num_segments: int = 16,
    seed: int = 0,
) -> list[tuple[float, float]]:
    """Apply simplex noise distortion to polygon edges for a hand-drawn look.

    Each edge is subdivided into `num_segments` segments.  Intermediate points
    are displaced perpendicular to the edge by an amount controlled by simplex
    noise.  The displacement tapers to zero at vertices via sin(t*pi) so that
    adjacent polygons sharing an edge produce identical distortions (no gaps).

    The noise anchor is derived from the canonical (lexicographically sorted)
    edge midpoint, ensuring two polygons that share an edge get the same curve.
    """
    from opensimplex import OpenSimplex

    if len(polygon) < 3:
        return polygon

    amplitude = min(canvas_width, canvas_height) * 0.01
    noise_gen = OpenSimplex(seed=seed)

    result: list[tuple[float, float]] = []
    n = len(polygon)

    for i in range(n):
        p0 = polygon[i]
        p1 = polygon[(i + 1) % n]

        # Canonical edge key: sort endpoints lexicographically so both
        # adjacent polygons use the same noise anchor for this edge.
        canonical = (p0[0], p0[1]) <= (p1[0], p1[1])
        anchor_x = (p0[0] + p1[0]) / 2
        anchor_y = (p0[1] + p1[1]) / 2
        # Direction sign: compensates for the perpendicular vector flipping
        # when the edge is traversed in non-canonical order.
        direction = 1.0 if canonical else -1.0

        # Edge direction and perpendicular
        ex = p1[0] - p0[0]
        ey = p1[1] - p0[1]
        edge_len = math.sqrt(ex * ex + ey * ey)
        if edge_len < 1e-6:
            result.append(p0)
            continue
        # Unit perpendicular (rotated 90 degrees CCW)
        nx = -ey / edge_len
        ny = ex / edge_len

        # Add the start vertex (no displacement)
        result.append(p0)

        # Subdivide and displace intermediate points
        for seg in range(1, num_segments):
            t = seg / num_segments
            # Linear interpolation along edge
            ix = p0[0] + t * ex
            iy = p0[1] + t * ey

            # sin(t*pi) envelope: zero at endpoints, max at midpoint
            envelope = math.sin(t * math.pi)

            # Use canonical t for noise sampling so both polygons sharing
            # this edge sample the same noise values at each physical point.
            # When traversing in non-canonical direction, t maps to (1-t).
            canonical_t = t if canonical else (1.0 - t)

            # Noise input: use anchor + canonical parameter for deterministic curve
            noise_val = noise_gen.noise2(
                anchor_x * 0.05 + canonical_t * 3.0,
                anchor_y * 0.05,
            )
            # direction compensates for perpendicular flip in non-canonical
            # traversal, so the physical displacement is identical.
            displacement = noise_val * amplitude * envelope * direction

            result.append((ix + nx * displacement, iy + ny * displacement))

    return result


def generate_voronoi_boundaries(
    region_layout: dict[str, dict],
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
) -> dict[str, dict]:
    """Generate Voronoi polygon boundaries from region layout centers.

    Args:
        region_layout: Output of _layout_regions(), mapping name → {"bounds", "color"}.
        canvas_width: Canvas width.
        canvas_height: Canvas height.

    Returns:
        dict mapping region name → {"polygon": [(x,y),...], "center": (cx,cy), "color": str}.
    """
    if not region_layout:
        return {}

    names = list(region_layout.keys())
    centers: list[tuple[float, float]] = []
    colors: list[str] = []

    for name in names:
        rd = region_layout[name]
        x1, y1, x2, y2 = rd["bounds"]
        centers.append(((x1 + x2) / 2, (y1 + y2) / 2))
        colors.append(rd["color"])

    # Fallback for < 2 regions: convert bounds to rectangle polygon
    if len(names) < 2:
        result: dict[str, dict] = {}
        for i, name in enumerate(names):
            rd = region_layout[name]
            x1, y1, x2, y2 = rd["bounds"]
            result[name] = {
                "polygon": [(x1, y1), (x2, y1), (x2, y2), (x1, y2)],
                "center": centers[i],
                "color": colors[i],
            }
        return result

    # Build Voronoi with mirror points to ensure edge regions are closed
    points = list(centers)
    cw = float(canvas_width)
    ch = float(canvas_height)
    n_orig = len(points)

    # Add 4 mirror points per seed, reflected across canvas boundaries
    for cx, cy in centers:
        points.append((-cx, cy))             # mirror across left edge
        points.append((2 * cw - cx, cy))     # mirror across right edge
        points.append((cx, -cy))             # mirror across bottom edge
        points.append((cx, 2 * ch - cy))     # mirror across top edge

    point_arr = np.array(points, dtype=np.float64)
    vor = Voronoi(point_arr)

    result = {}
    for i, name in enumerate(names):
        region_idx = vor.point_region[i]
        region = vor.regions[region_idx]

        if not region or -1 in region:
            # Open region — fallback to rectangle
            rd = region_layout[name]
            x1, y1, x2, y2 = rd["bounds"]
            result[name] = {
                "polygon": [(x1, y1), (x2, y1), (x2, y2), (x1, y2)],
                "center": centers[i],
                "color": colors[i],
            }
            continue

        # Extract Voronoi cell vertices
        verts = [(float(vor.vertices[vi][0]), float(vor.vertices[vi][1]))
                 for vi in region]

        # Clip to canvas
        clipped = _clip_polygon_to_canvas(verts, canvas_width, canvas_height)
        if len(clipped) < 3:
            # Degenerate — fallback to rectangle
            rd = region_layout[name]
            x1, y1, x2, y2 = rd["bounds"]
            clipped = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]

        # Distort edges for hand-drawn look.
        # Use a fixed seed (not per-region) so adjacent polygons sharing
        # an edge produce identical distortions with no gaps.
        clipped = _distort_polygon_edges(
            clipped,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            seed=42,
        )

        # Round coordinates
        clipped = [(round(x, 1), round(y, 1)) for x, y in clipped]

        result[name] = {
            "polygon": clipped,
            "center": (round(centers[i][0], 1), round(centers[i][1], 1)),
            "color": colors[i],
        }

    return result


# ── Layered layout engine (Story 7.7) ─────────────


# Canvas sizes for non-overworld layers (width, height) — 16:9 ratio
_LAYER_CANVAS_SIZES: dict[str, tuple[int, int]] = {
    "pocket": (1200, 675),
    "sky": (960, 540),
    "underground": (960, 540),
    "sea": (960, 540),
    "spirit": (640, 360),
}


def _distribute_in_bounds(
    locations: list[dict],
    bounds: tuple[float, float, float, float],
    user_overrides: dict[str, tuple[float, float]] | None = None,
) -> dict[str, tuple[float, float]]:
    """Place a small number of locations evenly within bounds without a solver.

    For 1 location: center. For 2-3: spread along the diagonal.
    User overrides take priority.
    """
    x1, y1, x2, y2 = bounds
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    overrides = user_overrides or {}
    result: dict[str, tuple[float, float]] = {}

    for i, loc in enumerate(locations):
        name = loc["name"]
        if name in overrides:
            result[name] = overrides[name]
            continue
        n = len(locations)
        if n == 1:
            result[name] = (cx, cy)
        else:
            t = i / (n - 1)  # 0.0 → 1.0
            margin = min((x2 - x1), (y2 - y1)) * 0.15
            result[name] = (
                x1 + margin + t * (x2 - x1 - 2 * margin),
                y1 + margin + t * (y2 - y1 - 2 * margin),
            )
    return result


# Maximum number of regions to solve individually; beyond this, merge the rest
MAX_SOLVER_REGIONS = 30


def _solve_region(
    region_name: str,
    region_bounds: tuple[float, float, float, float],
    locations: list[dict],
    constraints: list[dict],
    user_overrides: dict[str, tuple[float, float]] | None = None,
    first_chapter: dict[str, int] | None = None,
) -> dict[str, tuple[float, float]]:
    """Run ConstraintSolver for a single region's locations within its bounding box.

    Returns layout dict: name → (x, y).
    """
    if not locations:
        return {}

    # Fast path: few locations → distribute without solver overhead
    if len(locations) <= 3:
        return _distribute_in_bounds(locations, region_bounds, user_overrides)

    loc_names = {loc["name"] for loc in locations}

    # Filter constraints to only those referencing locations in this region
    region_constraints = [
        c for c in constraints
        if c["source"] in loc_names and c["target"] in loc_names
    ]

    solver = ConstraintSolver(
        locations,
        region_constraints,
        user_overrides=user_overrides,
        first_chapter=first_chapter,
        canvas_bounds=region_bounds,
    )
    coords, _, _ = solver.solve()
    return coords


def _solve_layer(
    layer_id: str,
    layer_type: str,
    locations: list[dict],
    constraints: list[dict],
    user_overrides: dict[str, tuple[float, float]] | None = None,
    first_chapter: dict[str, int] | None = None,
) -> dict[str, tuple[float, float]]:
    """Run layout for a non-overworld layer using an independent canvas.

    Returns layout dict: name → (x, y) in the layer's local coordinate system.
    """
    if not locations:
        return {}

    layer_cw, layer_ch = _LAYER_CANVAS_SIZES.get(layer_type, (640, 360))
    margin = max(10, min(layer_cw, layer_ch) // 20)
    bounds = (margin, margin, layer_cw - margin, layer_ch - margin)

    loc_names = {loc["name"] for loc in locations}
    layer_constraints = [
        c for c in constraints
        if c["source"] in loc_names and c["target"] in loc_names
    ]

    solver = ConstraintSolver(
        locations,
        layer_constraints,
        user_overrides=user_overrides,
        first_chapter=first_chapter,
        canvas_bounds=bounds,
    )
    coords, _, _ = solver.solve()
    return coords


def _annotate_portals(
    overworld_layout: dict[str, tuple[float, float]],
    portals: list[dict],
) -> list[dict]:
    """Generate portal marker items positioned at their source_location.

    Each portal item contains: name, x, y, source_layer, target_layer, is_portal=True.
    If source_location is not in the layout, falls back to nearest laid-out location.
    """
    if not portals or not overworld_layout:
        return []

    markers: list[dict] = []
    for portal in portals:
        src_loc = portal.get("source_location", "")
        if src_loc in overworld_layout:
            x, y = overworld_layout[src_loc]
        else:
            # Fallback: place near the nearest known location
            if overworld_layout:
                nearest = min(
                    overworld_layout.values(),
                    key=lambda pos: pos[0] ** 2 + pos[1] ** 2,
                )
                x, y = nearest[0] + 15, nearest[1] + 15
            else:
                continue

        markers.append({
            "name": portal.get("name", ""),
            "x": round(x, 1),
            "y": round(y, 1),
            "source_layer": portal.get("source_layer", ""),
            "target_layer": portal.get("target_layer", ""),
            "is_portal": True,
        })

    return markers


def compute_layered_layout(
    world_structure: dict,
    all_locations: list[dict],
    all_constraints: list[dict],
    user_overrides: dict[str, tuple[float, float]] | None = None,
    first_chapter: dict[str, int] | None = None,
    spatial_scale: str | None = None,
) -> dict[str, list[dict]]:
    """Compute per-layer layouts using region-aware solving.

    Args:
        world_structure: WorldStructure.model_dump() dict.
        all_locations: All location dicts from the map data pipeline.
        all_constraints: All spatial constraint dicts.
        user_overrides: User-adjusted coordinates.
        first_chapter: Location name → first chapter appearance.
        spatial_scale: SpatialScale value for dynamic canvas sizing.

    Returns:
        { layer_id: [{"name", "x", "y", "radius", ...}, ...] }
        The "overworld" layer also includes portal markers.
    """
    layers = world_structure.get("layers", [])
    portals = world_structure.get("portals", [])
    location_layer_map = world_structure.get("location_layer_map", {})
    location_region_map = world_structure.get("location_region_map", {})
    location_parents_ws = world_structure.get("location_parents", {})

    # Dynamic canvas size for overworld based on spatial scale
    canvas_w, canvas_h = SPATIAL_SCALE_CANVAS.get(
        spatial_scale or "", (CANVAS_WIDTH, CANVAS_HEIGHT)
    )
    margin_x = max(100, int(canvas_w * 0.07))
    margin_y = max(60, int(canvas_h * 0.07))
    overworld_bounds = (margin_x, margin_y, canvas_w - margin_x, canvas_h - margin_y)

    if not layers:
        return {}

    # Build location lookup
    loc_by_name: dict[str, dict] = {loc["name"]: loc for loc in all_locations}

    # Partition locations by layer
    layer_locations: dict[str, list[dict]] = {layer["layer_id"]: [] for layer in layers}
    unassigned: list[dict] = []

    for loc in all_locations:
        name = loc["name"]
        layer_id = location_layer_map.get(name, "overworld")
        if layer_id in layer_locations:
            layer_locations[layer_id].append(loc)
        else:
            # Instance layers or unknown → create bucket
            layer_locations.setdefault(layer_id, []).append(loc)

    result: dict[str, list[dict]] = {}

    for layer in layers:
        layer_id = layer["layer_id"]
        layer_type = layer.get("layer_type", "pocket")
        locs = layer_locations.get(layer_id, [])

        if not locs:
            result[layer_id] = []
            continue

        if layer_id == "overworld":
            # ── Overworld: solve per-region then merge ──
            regions = layer.get("regions", [])
            if regions:
                layout_coords = _solve_overworld_by_region(
                    regions, locs, all_constraints, location_region_map,
                    location_parents=location_parents_ws,
                    user_overrides=user_overrides,
                    first_chapter=first_chapter,
                    canvas_width=canvas_w,
                    canvas_height=canvas_h,
                )
            else:
                # No regions → global solve
                solver = ConstraintSolver(
                    locs, all_constraints,
                    user_overrides=user_overrides,
                    first_chapter=first_chapter,
                    canvas_bounds=overworld_bounds,
                )
                layout_coords, _, _ = solver.solve()

            layout_list = layout_to_list(layout_coords, locs)

            # Annotate portals
            portal_dicts = [
                {
                    "name": p.get("name", ""),
                    "source_layer": p.get("source_layer", ""),
                    "source_location": p.get("source_location", ""),
                    "target_layer": p.get("target_layer", ""),
                    "target_location": p.get("target_location", ""),
                    "is_bidirectional": p.get("is_bidirectional", True),
                }
                for p in portals
            ]
            portal_markers = _annotate_portals(layout_coords, portal_dicts)
            layout_list.extend(portal_markers)

            result[layer_id] = layout_list
        else:
            # ── Non-overworld layers: independent canvas ──
            layout_coords = _solve_layer(
                layer_id, layer_type, locs, all_constraints,
                user_overrides=user_overrides,
                first_chapter=first_chapter,
            )
            result[layer_id] = layout_to_list(layout_coords, locs)

    # Handle any extra instance layers not in world_structure.layers
    known_layer_ids = {layer["layer_id"] for layer in layers}
    for layer_id, locs in layer_locations.items():
        if layer_id not in known_layer_ids and locs:
            layout_coords = _solve_layer(
                layer_id, "pocket", locs, all_constraints,
                user_overrides=user_overrides,
                first_chapter=first_chapter,
            )
            result[layer_id] = layout_to_list(layout_coords, locs)

    return result


def _solve_overworld_by_region(
    regions: list[dict],
    locations: list[dict],
    constraints: list[dict],
    location_region_map: dict[str, str],
    location_parents: dict[str, str] | None = None,
    user_overrides: dict[str, tuple[float, float]] | None = None,
    first_chapter: dict[str, int] | None = None,
    canvas_width: int = CANVAS_WIDTH,
    canvas_height: int = CANVAS_HEIGHT,
) -> dict[str, tuple[float, float]]:
    """Solve overworld layout by partitioning into regions.

    Locations assigned to a region are solved within that region's bounding box.
    Unassigned locations go through a global fallback solve.
    """
    # ── Prune & deduplicate regions for Voronoi ──
    # Too many regions (e.g., 152 for 西游记) creates tiny Voronoi cells.
    # Strategy:
    # 1. Deduplicate variant names (南赡部洲 / 南瞻部洲 / 南赡养部洲 → keep best)
    # 2. Score by location count + continent bonus
    # 3. Only continent-scale names (洲 suffix) keep their cardinal_direction for
    #    Voronoi seeding; sub-regions lose it to avoid crowding direction sectors
    _CONTINENT_SUFFIX = "洲"

    # Count locations per region for importance ranking
    region_loc_count: dict[str, int] = {}
    all_region_names = {r.get("name", "") for r in regions}
    for loc in locations:
        name = loc["name"]
        if name in all_region_names:
            region_loc_count[name] = region_loc_count.get(name, 0) + 1
            continue
        rn = location_region_map.get(name)
        if rn:
            region_loc_count[rn] = region_loc_count.get(rn, 0) + 1

    # Import normalization for deduplication
    try:
        from src.extraction.fact_validator import _LOCATION_NAME_NORMALIZE
    except ImportError:
        _LOCATION_NAME_NORMALIZE = {}

    # Deduplicate: group by canonical name, keep the variant with most locations
    canonical_groups: dict[str, list[dict]] = {}
    for r in regions:
        rname = r.get("name", "")
        canon = _LOCATION_NAME_NORMALIZE.get(rname, rname)
        canonical_groups.setdefault(canon, []).append(r)

    deduped: list[dict] = []
    for canon, group in canonical_groups.items():
        # Pick the variant with the most locations
        best = max(group, key=lambda g: region_loc_count.get(g.get("name", ""), 0))
        # Merge cardinal_direction from any variant
        direction = best.get("cardinal_direction")
        if not direction:
            for g in group:
                if g.get("cardinal_direction"):
                    direction = g["cardinal_direction"]
                    break
        # Sum location counts across all variants
        total_locs = sum(region_loc_count.get(g.get("name", ""), 0) for g in group)
        deduped.append({
            "name": best.get("name", ""),
            "cardinal_direction": direction,
            "_loc_count": total_locs,
        })

    def _region_score(r: dict) -> float:
        rname = r.get("name", "")
        score = float(r.get("_loc_count", region_loc_count.get(rname, 0)))
        # Continent-scale names (ends with 洲) → always include
        if rname.endswith(_CONTINENT_SUFFIX):
            score += 20000
        return score

    scored = sorted(deduped, key=_region_score, reverse=True)
    pruned_regions = scored[:MAX_SOLVER_REGIONS]

    logger.info(
        "Pruned overworld regions from %d (deduped %d) to %d (top: %s)",
        len(regions), len(deduped), len(pruned_regions),
        ", ".join(f"{r.get('name','')}({r.get('cardinal_direction','-')})"
                  for r in pruned_regions[:6]),
    )

    # Build Voronoi inputs: only continent-scale (洲) regions keep cardinal
    # direction for seeding. Sub-regions use None to avoid crowding sectors.
    region_dicts = [
        {
            "name": r.get("name", ""),
            "cardinal_direction": (
                r.get("cardinal_direction")
                if r.get("name", "").endswith(_CONTINENT_SUFFIX)
                else None
            ),
        }
        for r in pruned_regions
    ]
    region_layout = _layout_regions(region_dicts, canvas_width=canvas_width, canvas_height=canvas_height)

    # Build a region name lookup for the pruned set
    pruned_region_name_set = {r["name"] for r in region_dicts}

    # Build parent chain for walking up to an ancestor region in the pruned set.
    # location_region_map maps locations to their direct region, but if that
    # region was pruned, we need to find its parent region. We build this by
    # treating location_region_map transitively: if "花果山" → "傲来国" and
    # "傲来国" → "东胜神洲", then 花果山 should inherit 东胜神洲's bounds.
    def _find_pruned_region(name: str) -> str | None:
        """Walk up the region chain to find an ancestor in the pruned set."""
        visited: set[str] = set()
        current = name
        for _ in range(10):  # max depth to avoid infinite loops
            rn = location_region_map.get(current)
            if rn is None or rn in visited:
                return None
            if rn in pruned_region_name_set:
                return rn
            visited.add(rn)
            current = rn
        return None

    # Identify continent-scale regions (these get cardinal-direction Voronoi cells)
    continent_region_names = {
        r["name"] for r in region_dicts
        if r["name"].endswith(_CONTINENT_SUFFIX)
    }

    def _find_continent_ancestor(name: str) -> str | None:
        """Walk up hierarchy to find a continent-scale ancestor (洲).

        Path 1 (authoritative): location_parents chain.
        Path 2 (fallback): location_region_map chain.
        """
        # Path 1: location_parents (authoritative hierarchy after consolidation)
        if location_parents:
            visited: set[str] = set()
            current = location_parents.get(name)
            while current and current not in visited:
                if current in continent_region_names:
                    return current
                visited.add(current)
                current = location_parents.get(current)

        # Path 2: location_region_map (fallback)
        visited2: set[str] = set()
        current2 = name
        for _ in range(10):
            rn = location_region_map.get(current2)
            if rn is None or rn in visited2:
                return None
            if rn in continent_region_names:
                return rn
            visited2.add(rn)
            current2 = rn
        return None

    # Partition locations by region.
    # Strategy: prefer continent-scale ancestors over intermediate sub-regions
    # so that locations end up in the correct cardinal-direction cell.
    region_locs: dict[str, list[dict]] = {r["name"]: [] for r in region_dicts}
    unassigned_locs: list[dict] = []

    for loc in locations:
        name = loc["name"]
        # Priority 1: continent-scale self-match (e.g., 东胜神洲)
        if name in continent_region_names:
            region_locs[name].append(loc)
            continue

        # Priority 2: find a continent-scale ancestor via parent chain
        # (e.g., 花果山 → 傲来国 → 东胜神洲)
        continent_anc = _find_continent_ancestor(name)
        if continent_anc:
            region_locs[continent_anc].append(loc)
            continue

        # Priority 3: direct region lookup (for locations without continent ancestry)
        region_name = location_region_map.get(name)
        if region_name and region_name in region_locs:
            region_locs[region_name].append(loc)
            continue

        # Priority 4: walk up location_parents chain to find any pruned region
        if location_parents:
            visited_p: set[str] = set()
            cur = location_parents.get(name)
            found_parent_region = False
            while cur and cur not in visited_p:
                if cur in pruned_region_name_set and cur in region_locs:
                    region_locs[cur].append(loc)
                    found_parent_region = True
                    break
                visited_p.add(cur)
                cur = location_parents.get(cur)
            if found_parent_region:
                continue

        # Priority 5: walk up location_region_map chain
        ancestor = _find_pruned_region(name)
        if ancestor:
            region_locs[ancestor].append(loc)
        else:
            unassigned_locs.append(loc)

    # Count non-empty regions
    non_empty = {rn: locs for rn, locs in region_locs.items() if locs}
    non_empty_count = len(non_empty)

    merged_layout: dict[str, tuple[float, float]] = {}
    margin_x = max(50, canvas_width // 20)
    margin_y = max(50, canvas_height // 20)
    fallback_bounds = (margin_x, margin_y, canvas_width - margin_x, canvas_height - margin_y)

    if non_empty_count > MAX_SOLVER_REGIONS:
        # ── Many regions: use a SINGLE global solver with per-location region bounds ──
        all_locs = locations
        loc_region_bounds: dict[str, tuple[float, float, float, float]] = {}
        for loc in all_locs:
            name = loc["name"]
            # Priority 1: continent-scale self-match
            if name in continent_region_names and name in region_layout:
                loc_region_bounds[name] = region_layout[name]["bounds"]
                continue
            # Priority 2: continent ancestor via parent chain
            ca = _find_continent_ancestor(name)
            if ca and ca in region_layout:
                loc_region_bounds[name] = region_layout[ca]["bounds"]
                continue
            # Priority 3: direct region lookup
            rn = location_region_map.get(name)
            if rn and rn in region_layout:
                loc_region_bounds[name] = region_layout[rn]["bounds"]
                continue
            # Priority 4: any pruned ancestor
            ancestor = _find_pruned_region(name)
            if ancestor and ancestor in region_layout:
                loc_region_bounds[name] = region_layout[ancestor]["bounds"]

        logger.info(
            "Using global solver for %d locations across %d regions "
            "(exceeds MAX_SOLVER_REGIONS=%d); %d have region bounds",
            len(all_locs), non_empty_count, MAX_SOLVER_REGIONS,
            len(loc_region_bounds),
        )

        coords, _, _ = ConstraintSolver.progressive_solve(
            all_locs, constraints,
            user_overrides=user_overrides,
            first_chapter=first_chapter,
            location_region_bounds=loc_region_bounds,
            canvas_bounds=fallback_bounds,
        )
        merged_layout.update(coords)
    else:
        # ── Few regions: solve per-region for better quality ──
        for region_name, rlocs in region_locs.items():
            if not rlocs:
                continue
            bounds = region_layout[region_name]["bounds"]
            coords = _solve_region(
                region_name, bounds, rlocs, constraints,
                user_overrides=user_overrides,
                first_chapter=first_chapter,
            )
            merged_layout.update(coords)

        # Solve unassigned locations with the full canvas
        if unassigned_locs:
            loc_region_bounds_ua: dict[str, tuple[float, float, float, float]] = {}
            for loc in unassigned_locs:
                name = loc["name"]
                if name in region_layout:
                    loc_region_bounds_ua[name] = region_layout[name]["bounds"]
                else:
                    rn = location_region_map.get(name)
                    if rn and rn in region_layout:
                        loc_region_bounds_ua[name] = region_layout[rn]["bounds"]
                    else:
                        ancestor = _find_pruned_region(name)
                        if ancestor and ancestor in region_layout:
                            loc_region_bounds_ua[name] = region_layout[ancestor]["bounds"]

            coords, _, _ = ConstraintSolver.progressive_solve(
                unassigned_locs, constraints,
                user_overrides=user_overrides,
                first_chapter=first_chapter,
                location_region_bounds=loc_region_bounds_ua,
                canvas_bounds=fallback_bounds,
            )
            merged_layout.update(coords)

    return merged_layout



