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

from .constants import (
    DEFAULT_FAR_DIST,
    DEFAULT_NEAR_DIST,
    _CELESTIAL_KEYWORDS,
    _CONF_RANK,
    _DIRECTION_VECTORS,
    _UNDERWORLD_KEYWORDS,
)

# ── Distance parsing ───────────────────────────────

# Travel speed in canvas-units per day
_SPEED_MAP = {
    "步行": 30, "走": 30, "行走": 30,
    "骑马": 60, "骑": 60, "马": 60,
    "飞行": 200, "飞": 200, "御剑": 200, "遁光": 200,
    "传送": 0,
}

_CHINESE_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                   "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
                   "百": 100, "千": 1000, "万": 10000, "数": 3, "几": 3}

_DAY_PATTERN = re.compile(
    r"([一二三四五六七八九十百千万数几\d]+)\s*[天日]"
)
_LI_PATTERN = re.compile(
    r"([一二三四五六七八九十百千万数几\d]+)\s*[里]"
)

def _parse_chinese_number(s: str) -> float:
    """Parse simple Chinese number strings like '三', '十五', '百' to float."""
    if s.isdigit():
        return float(s)
    # Try direct lookup
    if s in _CHINESE_DIGITS:
        return float(_CHINESE_DIGITS[s])
    # Handle compound like 三十, 十五, 三百
    total = 0.0
    current = 0.0
    for ch in s:
        if ch in _CHINESE_DIGITS:
            val = _CHINESE_DIGITS[ch]
            if val >= 10:  # multiplier
                if current == 0:
                    current = 1
                total += current * val
                current = 0
            else:
                current = val
        elif ch.isdigit():
            current = current * 10 + int(ch)
    total += current
    return total if total > 0 else 3.0  # fallback


def parse_distance(value: str) -> float:
    """Convert a distance description to canvas units.

    Examples:
      "三天路程（步行）" → 3 * 30 = 90
      "百里" → 100 * 0.5 = 50
      "very_near" → 60
      "数日飞行" → 3 * 200 = 600 → clamped to 400
    """
    if not value:
        return DEFAULT_NEAR_DIST

    # Check for keywords
    lower = value.lower()
    if "very_near" in lower or "很近" in value:
        return DEFAULT_NEAR_DIST
    if "near" in lower or "近" in value:
        return DEFAULT_NEAR_DIST
    if "far" in lower or "远" in value or "遥远" in value:
        return DEFAULT_FAR_DIST

    # Try to detect travel mode
    speed = 30  # default: walking
    for keyword, spd in _SPEED_MAP.items():
        if keyword in value:
            speed = spd
            break

    # Try day-based pattern: "三天", "5日"
    m = _DAY_PATTERN.search(value)
    if m:
        days = _parse_chinese_number(m.group(1))
        dist = days * speed
        return min(dist, 400)  # clamp to prevent dominating the canvas

    # Try li-based pattern: "百里", "三千里"
    m = _LI_PATTERN.search(value)
    if m:
        li = _parse_chinese_number(m.group(1))
        # 1 里 ≈ 0.5 canvas units (scaled for reasonable map)
        dist = li * 0.5
        return min(dist, 400)

    return DEFAULT_NEAR_DIST


# ── Conflict detection ─────────────────────────────


def _detect_and_remove_conflicts(
    constraints: list[dict],
) -> list[dict]:
    """Remove conflicting direction constraints, keeping higher confidence."""
    # Group direction constraints by (source, target) pair (unordered)
    direction_map: dict[tuple[str, str], list[dict]] = {}
    non_direction = []

    for c in constraints:
        if c["relation_type"] == "direction":
            key = tuple(sorted([c["source"], c["target"]]))
            direction_map.setdefault(key, []).append(c)
        else:
            non_direction.append(c)

    kept_directions = []
    for key, group in direction_map.items():
        if len(group) == 1:
            kept_directions.append(group[0])
            continue

        # Check for conflicts: e.g., A north_of B AND B north_of A
        # (which means A south_of B conflict)
        best = max(group, key=lambda c: _CONF_RANK.get(c["confidence"], 1))
        # Check if there are contradictory directions
        has_conflict = False
        for c in group:
            if c is best:
                continue
            # If same pair has opposite directions, it's a conflict
            if _are_opposing(best, c):
                has_conflict = True
                logger.warning(
                    "Spatial conflict: %s %s %s vs %s %s %s — keeping higher confidence",
                    best["source"], best["value"], best["target"],
                    c["source"], c["value"], c["target"],
                )
        if has_conflict:
            kept_directions.append(best)
        else:
            kept_directions.extend(group)

    return non_direction + kept_directions


def _are_opposing(c1: dict, c2: dict) -> bool:
    """Check if two direction constraints are contradictory."""
    opposites = {
        "north_of": "south_of", "south_of": "north_of",
        "east_of": "west_of", "west_of": "east_of",
        "northeast_of": "southwest_of", "southwest_of": "northeast_of",
        "northwest_of": "southeast_of", "southeast_of": "northwest_of",
    }
    v1 = c1["value"]
    v2 = c2["value"]
    # Direct opposition
    if v1 in opposites and opposites[v1] == v2:
        # Check if it's the same directional assertion
        if c1["source"] == c2["source"] and c1["target"] == c2["target"]:
            return True
        # Or reversed pair with same direction
        if c1["source"] == c2["target"] and c1["target"] == c2["source"]:
            return True
    # Same direction but reversed pair: A north_of B AND B north_of A
    if v1 == v2 and c1["source"] == c2["target"] and c1["target"] == c2["source"]:
        return True
    return False


# ── Constraint Solver ──────────────────────────────


# Default max solver locations. Dynamically scaled per region in _select_solver_locations.
_DEFAULT_MAX_SOLVER_LOCATIONS = 80


def _is_celestial(name: str) -> bool:
    """Check if a location name indicates a celestial/heavenly place."""
    return any(kw in name for kw in _CELESTIAL_KEYWORDS)


def _is_underworld(name: str) -> bool:
    """Check if a location name indicates an underworld place."""
    return any(kw in name for kw in _UNDERWORLD_KEYWORDS)


def _is_non_geographic(name: str) -> bool:
    """Check if a location is not a physical geographic place."""
    return _is_celestial(name) or _is_underworld(name)


def _detect_narrative_axis(
    constraints: list[dict],
    first_chapter: dict[str, int],
    locations: list[dict] | None = None,
) -> tuple[float, float]:
    """Detect the dominant travel direction of the story.

    Strategy:
    1. Look at large-scale geographic locations (洲/国/域/界) with directional
       names (东/西/南/北) to find the continental-level travel axis.
    2. Use the protagonist's trajectory (location visit order) correlated with
       contains/direction relationships.
    3. Fall back to direction constraints weighted by chapter separation.

    Returns a unit vector (dx, dy) pointing in the travel direction.
    """
    if not first_chapter:
        return (-1.0, 0.0)

    # ── Strategy 1: Large-scale geographic name analysis ──
    # Only consider significant locations (level 0-1, or macro types like 洲/国/域)
    _MACRO_TYPE_KW = ("洲", "国", "域", "界", "大陆", "大海", "海", "部洲")

    loc_lookup: dict[str, dict] = {}
    if locations:
        loc_lookup = {loc["name"]: loc for loc in locations}

    def is_macro(name: str) -> bool:
        """Is this a macro-scale geographic entity?"""
        info = loc_lookup.get(name, {})
        loc_type = info.get("type", "")
        level = info.get("level", 99)
        if level <= 1:
            return True
        if any(kw in loc_type for kw in _MACRO_TYPE_KW):
            return True
        if any(kw in name for kw in _MACRO_TYPE_KW):
            return True
        return False

    east_chapters: list[int] = []
    west_chapters: list[int] = []

    for name, ch in first_chapter.items():
        if _is_non_geographic(name):
            continue
        if not is_macro(name):
            continue
        if "东" in name:
            east_chapters.append(ch)
        if "西" in name:
            west_chapters.append(ch)

    net_dx, net_dy = 0.0, 0.0

    if east_chapters and west_chapters:
        logger.info(
            "Macro east-locations: %s, west-locations: %s",
            [(n, first_chapter[n]) for n in first_chapter
             if "东" in n and is_macro(n) and not _is_non_geographic(n)],
            [(n, first_chapter[n]) for n in first_chapter
             if "西" in n and is_macro(n) and not _is_non_geographic(n)],
        )

    # ── Strategy 2: Use contains hierarchy to find starting region ──
    # If location A contains the earliest-appearing locations, A is the start.
    # Check if contains constraints link early locations to 东/西 regions.
    start_region_dir = 0  # +1 = east start, -1 = west start
    earliest_locs = sorted(
        [(ch, name) for name, ch in first_chapter.items()
         if ch > 0 and not _is_non_geographic(name)],
        key=lambda x: x[0],
    )[:10]  # top 10 earliest locations
    earliest_names = {name for _, name in earliest_locs}

    for c in constraints:
        if c["relation_type"] != "contains":
            continue
        parent_name = c["source"]
        child_name = c["target"]
        # If a 东-named region contains an early location, east is the start
        if child_name in earliest_names or parent_name in earliest_names:
            region = parent_name  # the containing region
            if "东" in region:
                start_region_dir += 1
            elif "西" in region:
                start_region_dir -= 1

    # Also check parent fields directly
    for _, name in earliest_locs:
        info = loc_lookup.get(name, {})
        parent = info.get("parent", "")
        if parent and "东" in parent:
            start_region_dir += 1
        elif parent and "西" in parent:
            start_region_dir -= 1

    if start_region_dir > 0:
        # East is the starting region → journey goes east to west
        net_dx = -1.0
        logger.info("Contains hierarchy: east is start region (score=%d) → westward", start_region_dir)
    elif start_region_dir < 0:
        net_dx = 1.0
        logger.info("Contains hierarchy: west is start region (score=%d) → eastward", start_region_dir)

    if abs(net_dx) > 0.01 or abs(net_dy) > 0.01:
        magnitude = math.sqrt(net_dx ** 2 + net_dy ** 2)
        return (net_dx / magnitude, net_dy / magnitude)

    # ── Strategy 2.5: Aggregate direction constraints (LLM anchor ×3) ──
    # Count direction constraint votes; llm_anchor constraints get 3× weight
    dir_votes: dict[str, float] = {}  # direction → accumulated weight
    for c in constraints:
        if c["relation_type"] != "direction":
            continue
        direction = c.get("value", "")
        if direction not in _DIRECTION_VECTORS:
            continue
        w = 3.0 if c.get("source_type") == "llm_anchor" else 1.0
        dir_votes[direction] = dir_votes.get(direction, 0) + w

    if dir_votes:
        total_votes = sum(dir_votes.values())
        # Check if 70%+ of direction votes point in one direction.
        # Minimum 3 weighted votes to avoid noise from 1-2 stray constraints.
        for direction, count in sorted(dir_votes.items(), key=lambda x: -x[1]):
            if count >= total_votes * 0.7 and count >= 3:
                vec = _DIRECTION_VECTORS[direction]
                logger.info(
                    "Direction constraint majority: %s (%.0f%% of %.0f votes)",
                    direction, count / total_votes * 100, total_votes,
                )
                net_dx += vec[0] * 2.0
                net_dy += vec[1] * 2.0
                break

    if abs(net_dx) > 0.5 or abs(net_dy) > 0.5:
        magnitude = math.sqrt(net_dx ** 2 + net_dy ** 2)
        return (net_dx / magnitude, net_dy / magnitude)

    # ── Strategy 3: Direction constraints weighted by chapter separation ──
    for c in constraints:
        if c["relation_type"] != "direction":
            continue
        vec = _DIRECTION_VECTORS.get(c["value"])
        if vec is None:
            continue

        # LLM anchor constraints get 3× weight even in Strategy 3
        base_w = 3.0 if c.get("source_type") == "llm_anchor" else 1.0

        src_ch = first_chapter.get(c["source"], 0)
        tgt_ch = first_chapter.get(c["target"], 0)
        if src_ch == 0 or tgt_ch == 0:
            # For llm_anchor constraints without chapter info, still count
            if c.get("source_type") == "llm_anchor":
                net_dx += vec[0] * base_w
                net_dy += vec[1] * base_w
            continue

        ch_diff = src_ch - tgt_ch
        if abs(ch_diff) < 10 and c.get("source_type") != "llm_anchor":
            continue

        weight = base_w * (1.0 if abs(ch_diff) < 20 else 2.0)
        if ch_diff > 0:
            net_dx += vec[0] * weight
            net_dy += vec[1] * weight
        else:
            net_dx -= vec[0] * weight
            net_dy -= vec[1] * weight

    if abs(net_dx) > 0.5 or abs(net_dy) > 0.5:
        magnitude = math.sqrt(net_dx ** 2 + net_dy ** 2)
        return (net_dx / magnitude, net_dy / magnitude)

    return (-1.0, 0.0)  # default: westward
