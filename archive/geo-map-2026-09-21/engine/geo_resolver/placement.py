"""未解析地名的坐标估算（自 geo_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
import math
import random
import re

from .constants import _NON_GEO_PATTERNS

logger = logging.getLogger("src.services.geo_resolver")

# ── Unresolved location geo_coords estimation ──────────


_GOLDEN_ANGLE = math.pi * (3 - math.sqrt(5))  # ≈ 2.3999... rad ≈ 137.5°


def _find_resolved_ancestor(
    name: str,
    parent_map: dict[str, str | None],
    resolved: dict[str, tuple[float, float]],
) -> tuple[float, float] | None:
    """Walk up the parent chain to find the first resolved ancestor.

    Returns the ancestor's (lat, lng) or None if no resolved ancestor exists.
    Cycle-safe: stops after visiting 20 nodes.
    """
    current = parent_map.get(name)
    visited: set[str] = {name}
    depth = 0
    while current and depth < 20:
        if current in resolved:
            return resolved[current]
        if current in visited:
            break  # cycle
        visited.add(current)
        current = parent_map.get(current)
        depth += 1
    return None


def _find_name_containment_anchor(
    name: str,
    resolved: dict[str, tuple[float, float]],
) -> tuple[float, float] | None:
    """Check if the unresolved name contains a resolved location name.

    E.g., "旧金山机场" contains "旧金山" → use 旧金山's coordinates.
    Picks the longest matching resolved name to avoid false positives.
    """
    best_match: str | None = None
    best_len = 0
    for resolved_name in resolved:
        if len(resolved_name) < 2:
            continue
        if resolved_name in name and resolved_name != name and len(resolved_name) > best_len:
            best_match = resolved_name
            best_len = len(resolved_name)
    if best_match:
        return resolved[best_match]
    return None


def _compute_largest_cluster_centroid(
    resolved: dict[str, tuple[float, float]],
) -> tuple[float, float]:
    """Compute centroid of the largest geographic cluster of resolved locations.

    Uses simple grid-based clustering: divide the world into 30° cells,
    find the cell with the most points, compute its centroid.
    This avoids the "Atlantic Ocean centroid" problem when resolved locations
    span multiple continents (e.g., US + China + Vietnam).
    """
    if not resolved:
        return (0.0, 0.0)

    # Grid-based clustering (30° cells ≈ 3000km)
    cell_size = 30.0
    cells: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for lat, lng in resolved.values():
        cell = (int(lat // cell_size), int(lng // cell_size))
        cells.setdefault(cell, []).append((lat, lng))

    # Find the largest cluster
    largest = max(cells.values(), key=len)
    avg_lat = sum(c[0] for c in largest) / len(largest)
    avg_lng = sum(c[1] for c in largest) / len(largest)
    return (avg_lat, avg_lng)


def _estimate_geo_scale(name: str) -> float:
    """Estimate geographic radius (degrees) from location name suffix.

    Chinese place names encode geographic scale via suffix:
      省/洲/高原 → large region (~2°)
      市/地区/盆地 → city/prefecture (~0.5°)
      县/区 → county (~0.15°)
      镇/乡/公社 → town (~0.05°)
      村/寨/屯 → village (~0.02°)
      街/路/巷/家/铺 → micro (~0.008°)
    """
    if re.search(r"省$|洲$|高原$|平原$|山脉$", name):
        return 2.0
    if re.search(r"市$|地区$|盆地$|流域$", name):
        return 0.5
    if re.search(r"县$|区$|城$", name):
        return 0.15
    if re.search(r"镇$|乡$|公社$|矿$", name):
        return 0.05
    if re.search(r"村$|寨$|屯$|庄$|坪$|湾$|沟$", name):
        return 0.02
    if re.search(r"街$|路$|巷$|铺$|家$|楼$|院$|窑$|窑洞$", name):
        return 0.008
    return 0.1  # default: county-ish


def place_unresolved_geo_coords(
    unresolved_names: list[str],
    resolved: dict[str, tuple[float, float]],
    parent_map: dict[str, str | None],
) -> dict[str, tuple[float, float]]:
    """Estimate lat/lng for unresolved locations by proximity to resolved neighbors.

    Resolution strategies (in priority order):
      1. Walk parent chain → find first resolved ancestor
      2. Name containment → "旧金山机场" contains resolved "旧金山"
      3. Resolved sibling → same parent has a resolved child
      4. Largest-cluster centroid → centroid of densest geographic cluster
         (avoids placing orphans in the ocean for multi-continent novels)

    Uses golden-angle (sunflower seed) distribution with:
      - Adaptive radius based on parent's geographic scale (省/市/县/镇/村)
      - Group-size scaling (more children → slightly larger radius)
      - Gaussian noise to break geometric ring patterns

    Returns {name: (lat, lng)} for each unresolved name that could be placed.
    """
    if not resolved or not unresolved_names:
        return {}

    rng = random.Random(42)  # deterministic but natural-looking

    # Build reverse parent map: parent -> [children]
    children_of: dict[str, list[str]] = {}
    for child, parent in parent_map.items():
        if parent:
            children_of.setdefault(parent, []).append(child)

    # Fallback centroid: largest cluster, not global average
    fallback_centroid = _compute_largest_cluster_centroid(resolved)

    result: dict[str, tuple[float, float]] = {}

    # Group unresolved by anchor strategy for better scatter
    groups: dict[str, list[str]] = {}  # anchor_key -> [names]
    anchors: dict[str, tuple[float, float]] = {}  # anchor_key -> (lat, lng)
    anchor_parents: dict[str, str] = {}  # anchor_key -> parent name (for scale)

    for name in unresolved_names:
        if name in resolved:
            continue  # already resolved

        anchor_coord = None
        anchor_key = None
        anchor_parent_name = ""

        # Strategy 1: walk up parent chain to find ANY resolved ancestor
        ancestor_coord = _find_resolved_ancestor(name, parent_map, resolved)
        if ancestor_coord:
            # Use the direct parent's name for grouping if possible
            direct_parent = parent_map.get(name, "")
            anchor_coord = ancestor_coord
            anchor_key = f"ancestor:{direct_parent or name}"
            anchor_parent_name = direct_parent or name
        else:
            # Strategy 2: name containment (旧金山机场 → 旧金山)
            containment_coord = _find_name_containment_anchor(name, resolved)
            if containment_coord:
                anchor_coord = containment_coord
                anchor_key = f"contain:{name}"
                anchor_parent_name = name
            else:
                # Strategy 3: find a resolved sibling (same parent)
                # Skip when siblings span > 40° (multi-continent parent like "天下"
                # whose children are 美国, 南美洲, 澳洲 → centroid in ocean)
                parent = parent_map.get(name)
                if parent and parent in children_of:
                    siblings = children_of[parent]
                    sibling_coords = [
                        resolved[s] for s in siblings
                        if s in resolved and s != name
                    ]
                    if sibling_coords:
                        lats = [c[0] for c in sibling_coords]
                        lngs = [c[1] for c in sibling_coords]
                        lat_span = max(lats) - min(lats)
                        lng_span = max(lngs) - min(lngs)
                        if lat_span <= 40 and lng_span <= 40:
                            avg_lat = sum(lats) / len(lats)
                            avg_lng = sum(lngs) / len(lngs)
                            anchor_coord = (avg_lat, avg_lng)
                            anchor_key = f"sibling:{parent}"
                            anchor_parent_name = parent

        # Strategy 4: largest-cluster centroid
        if anchor_coord is None:
            # Skip generic terrain terms (森林, 高山, 河流, etc.) that have no
            # parent chain — they are not meaningful geographic positions and
            # placing them at the cluster centroid pollutes the map.
            if _NON_GEO_PATTERNS.search(name):
                continue
            anchor_coord = fallback_centroid
            anchor_key = "cluster"
            anchor_parent_name = "region"

        anchors[anchor_key] = anchor_coord
        groups.setdefault(anchor_key, []).append(name)
        anchor_parents[anchor_key] = anchor_parent_name

    # Place each group using sunflower seed + noise around its anchor
    for anchor_key, names in groups.items():
        center = anchors[anchor_key]
        n = len(names)

        # Adaptive radius from parent scale (county=0.15°, village=0.02°, etc.)
        parent_name = anchor_parents.get(anchor_key, "")
        base_radius = _estimate_geo_scale(parent_name)
        # Scale up slightly for large groups to avoid overcrowding
        group_scale = 1.0 + 0.3 * math.log2(max(n, 1))
        radius = base_radius * group_scale

        for i, name in enumerate(names):
            angle = i * _GOLDEN_ANGLE
            # sqrt scaling fills the circle from center outward
            frac = (i + 1) / max(n, 1)
            r = radius * (0.3 + 0.7 * math.sqrt(frac))
            # Gaussian noise breaks ring pattern (±15% of current radius)
            r *= 1.0 + rng.gauss(0, 0.15)
            angle += rng.gauss(0, 0.2)  # ±11° angular jitter
            lat = center[0] + r * math.cos(angle)
            lng = center[1] + r * math.sin(angle)
            result[name] = (lat, lng)

    if result:
        logger.info(
            "place_unresolved_geo_coords: estimated %d / %d unresolved locations",
            len(result), len(unresolved_names),
        )
    return result
