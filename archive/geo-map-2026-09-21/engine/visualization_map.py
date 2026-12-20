# ─────────────────────────────────────────────────────────────────────────────
# ⚠️ ADR-0002 冻结区（2026-09-03 决策 · 09-04 修订口径）
# 本模块封版：不新增功能、不做重构（影响使用的 bug 照常修）。
# 范围与解冻条件 → docs/adr/ADR-0002-freeze-geo-map-subsystem.md
# 归档方案（A 档，**尚未执行**）→ docs/reviews/10-geo-archive-impact-inventory.md
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import logging
from collections import defaultdict
from pathlib import Path


from src.db import world_structure_store
from src.infra.config import DATA_DIR
from src.models.world_structure import LayerType
from src.services.alias_resolver import build_alias_map
from src.services.conflict_detector import (
    _detect_direction_conflicts,
    _detect_distance_conflicts,
    _detect_location_conflicts,
)
from src.services.geo_resolver import (
    auto_resolve as geo_auto_resolve,
    place_unresolved_geo_coords,
)
from src.services.map_layout_service import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    SPATIAL_SCALE_CANVAS,
    _layout_regions,
    compute_chapter_hash,
    compute_layered_layout,
    generate_landmasses,
    generate_rivers,
    generate_roads,
    generate_terrain,
    generate_voronoi_boundaries,
    place_unresolved_near_neighbors,
)
# 2026-09-19：改用抽出的独立模块，地图读路径不再依赖冻结区（ADR-0002 归档）
from src.services.geo_tiering import classify_icon as _classify_icon
from src.services.geo_tiering import classify_tier as _classify_tier
from src.extraction.fact_validator import _LOCATION_NAME_NORMALIZE

logger = logging.getLogger(__name__)


# ── geo_type 惰性回填 ─────────────────────────────────────
# geo_type 是后加的字段：老书的世界观快照里没有。地图请求发现缺失时
# 后台补测一次并落库（自愈缓存），下次请求即生效；不阻塞当前响应。
_geo_backfill_tasks: set[asyncio.Task] = set()


def _schedule_geo_type_backfill(novel_id: str, ws) -> None:
    from src.services.geo_resolver.resolver import GeoResolver
    from src.services.geo_resolver.scoping import detect_geo_scope

    async def _run() -> None:
        try:
            names = list(ws.location_tiers.keys()) or list(ws.location_layer_map.keys())
            if not names:
                return
            geo_scope = detect_geo_scope(ws.novel_genre_hint, names)
            geo_type = "fantasy"
            if geo_scope != "none":
                resolver = GeoResolver(dataset_key=geo_scope)
                await resolver.ensure_ready()
                geo_type = resolver.detect_geo_type(names)
            ws.geo_type = geo_type
            await world_structure_store.save(novel_id, ws)
            logger.info("geo_type backfilled for novel %s: %s", novel_id, geo_type)
        except Exception:
            logger.warning("geo_type backfill failed for novel %s", novel_id, exc_info=True)

    task = asyncio.create_task(_run())
    _geo_backfill_tasks.add(task)
    task.add_done_callback(_geo_backfill_tasks.discard)
from .graph import _OCEAN_ICON_TYPES, _OCEAN_TYPE_KEYWORDS_VIS, _get_earlier_location_names, _load_facts_in_range, get_analyzed_range
from .layout import _build_ws_summary, _compute_or_load_layout, _load_cached_layer_layout, _load_geo_overrides, _load_locked_parents, _load_user_overrides, _save_cached_layer_layout

def _is_water_location(
    name: str,
    loc_lookup: dict[str, dict],
    _cache: dict[str, bool] | None = None,
    _depth: int = 0,
) -> bool:
    """Triple water detection: icon + type keywords + parent chain (max 5 levels).

    Returns True if this location should stay in sea (is a water body).
    """
    if _cache is not None and name in _cache:
        return _cache[name]

    loc = loc_lookup.get(name)
    if not loc:
        return False

    # Layer 1: icon-based detection
    icon = loc.get("icon", "generic")
    if icon in _OCEAN_ICON_TYPES:
        if _cache is not None:
            _cache[name] = True
        return True

    # Layer 2: type keyword detection
    loc_type = loc.get("type", "")
    if any(kw in loc_type for kw in _OCEAN_TYPE_KEYWORDS_VIS):
        if _cache is not None:
            _cache[name] = True
        return True

    # Layer 3: parent chain — if any ancestor is a water body, this is too
    if _depth < 5:
        parent = loc.get("parent", "")
        if parent and parent != name:
            if _is_water_location(parent, loc_lookup, _cache, _depth + 1):
                if _cache is not None:
                    _cache[name] = True
                return True

    if _cache is not None:
        _cache[name] = False
    return False


def _snap_sea_orphans_to_land(
    layout_data: list[dict],
    locations: list[dict],
    landmass_result: dict,
    spatial_constraints: list[dict],
) -> int:
    """Snap non-ocean locations that fell into the sea toward nearby land locations.

    Triple water detection (icon + type + parent chain). Recursive snap ensures
    children of snapped parents also move to land. Returns total snap count.
    """
    import math
    import numpy as np
    from scipy.spatial import KDTree

    land_mask = landmass_result.get("_land_mask")
    cell_size = landmass_result.get("_cell_size", 8.0)
    if land_mask is None:
        return 0

    grid_h, grid_w = land_mask.shape

    # Build location lookup for triple water detection
    loc_lookup: dict[str, dict] = {loc["name"]: loc for loc in locations}
    water_cache: dict[str, bool] = {}

    # Build ocean name set using triple detection
    ocean_names: set[str] = set()
    for loc in locations:
        if _is_water_location(loc["name"], loc_lookup, water_cache):
            ocean_names.add(loc["name"])

    def _is_on_land(x: float, y: float) -> bool:
        gxi = int(round(x / cell_size))
        gyi = int(round(y / cell_size))
        if 0 <= gyi < grid_h and 0 <= gxi < grid_w:
            return bool(land_mask[gyi, gxi])
        return False

    loc_parent = {loc["name"]: loc.get("parent") for loc in locations}
    layout_map = {item["name"]: item for item in layout_data if not item.get("is_portal")}

    golden_angle = math.pi * (3 - math.sqrt(5))
    anchor_counter: dict[str, int] = {}

    def _snap_one(item: dict, anchor: dict) -> None:
        """Snap a single item near an anchor using sunflower distribution."""
        anchor_name = anchor["name"]
        count = anchor_counter.get(anchor_name, 0)
        anchor_counter[anchor_name] = count + 1

        angle = golden_angle * count
        base_r = 40 + 10 * (count // 8)
        new_x = anchor["x"] + base_r * math.cos(angle)
        new_y = anchor["y"] + base_r * math.sin(angle)

        if not _is_on_land(new_x, new_y):
            new_x = anchor["x"] * 0.8 + new_x * 0.2
            new_y = anchor["y"] * 0.8 + new_y * 0.2

        item["x"] = round(new_x, 1)
        item["y"] = round(new_y, 1)

    # ── Recursive snap loop (max 3 rounds) ──
    total_snapped = 0
    rounds_done = 0
    for round_num in range(3):
        # Re-classify on each round (newly snapped parents become land anchors)
        land_items: list[dict] = []
        sea_orphans: list[dict] = []

        for item in layout_data:
            name = item.get("name", "")
            if item.get("is_portal") or not name:
                continue
            if name in ocean_names:
                continue
            if _is_on_land(item["x"], item["y"]):
                land_items.append(item)
            else:
                sea_orphans.append(item)

        if not sea_orphans or not land_items:
            break

        land_coords = np.array([(it["x"], it["y"]) for it in land_items], dtype=np.float64)
        land_tree = KDTree(land_coords)

        round_snapped = 0
        for item in sea_orphans:
            name = item["name"]
            # Priority 1: snap to parent if parent is on land
            parent = loc_parent.get(name)
            anchor = None
            if parent and parent in layout_map:
                p_item = layout_map[parent]
                if _is_on_land(p_item["x"], p_item["y"]):
                    anchor = p_item

            # Priority 2: nearest land location
            if anchor is None:
                _, idx = land_tree.query([item["x"], item["y"]])
                anchor = land_items[idx]

            _snap_one(item, anchor)
            round_snapped += 1

        total_snapped += round_snapped
        rounds_done = round_num + 1
        if round_snapped == 0:
            break

        logger.debug("Sea snap round %d: snapped %d locations", round_num + 1, round_snapped)

    if total_snapped:
        logger.info("Total sea-orphan snap: %d locations (%d rounds)", total_snapped, rounds_done)

    return total_snapped


_CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1}

# Valid direction enum values expected by the constraint solver
_VALID_DIRECTION_VALUES = {
    "north_of", "south_of", "east_of", "west_of",
    "northeast_of", "northwest_of", "southeast_of", "southwest_of",
}

# Chinese direction → English enum
_CHINESE_DIRECTION_MAP = {
    "北": "north_of", "北方": "north_of", "北边": "north_of", "以北": "north_of",
    "北面": "north_of", "北侧": "north_of", "北向": "north_of", "在北": "north_of",
    "南": "south_of", "南方": "south_of", "南边": "south_of", "以南": "south_of",
    "南面": "south_of", "南侧": "south_of", "南向": "south_of", "在南": "south_of",
    "东": "east_of", "东方": "east_of", "东边": "east_of", "以东": "east_of",
    "东面": "east_of", "东侧": "east_of", "东向": "east_of", "在东": "east_of",
    "西": "west_of", "西方": "west_of", "西边": "west_of", "以西": "west_of",
    "西面": "west_of", "西侧": "west_of", "西向": "west_of", "在西": "west_of",
    "东北": "northeast_of", "西北": "northwest_of",
    "东南": "southeast_of", "西南": "southwest_of",
    "东北方": "northeast_of", "西北方": "northwest_of",
    "东南方": "southeast_of", "西南方": "southwest_of",
}


def _clean_spatial_constraints(
    constraints: list[dict],
    locations: list[dict],
) -> list[dict]:
    """Post-process spatial constraints to fix common LLM extraction errors.

    1. Fix inverted contains relationships using hierarchy levels.
    2. Normalize Chinese direction values to English enum.
    3. Remove constraints with invalid/unparseable values.
    """
    # Build lookup tables
    loc_level = {loc["name"]: loc.get("level", 0) for loc in locations}
    loc_parent = {loc["name"]: loc.get("parent") for loc in locations}
    loc_names_set = {loc["name"] for loc in locations}

    cleaned = []
    fixed = 0
    removed = 0
    dangling = 0

    for c in constraints:
        # ── Filter dangling references: source/target must exist in locations ──
        if c["source"] not in loc_names_set or c["target"] not in loc_names_set:
            dangling += 1
            continue

        rtype = c["relation_type"]

        # ── Fix contains inversions ──
        if rtype == "contains":
            src, tgt = c["source"], c["target"]
            src_level = loc_level.get(src, 0)
            tgt_level = loc_level.get(tgt, 0)

            # Check if source is actually a child of target (inverted)
            if loc_parent.get(src) == tgt:
                # Swap: target should contain source
                c = {**c, "source": tgt, "target": src}
                fixed += 1
            elif loc_parent.get(tgt) == src:
                pass  # Correct: source contains target
            elif src_level > tgt_level:
                # Higher level = deeper in hierarchy = smaller area → likely inverted
                c = {**c, "source": tgt, "target": src}
                fixed += 1

            cleaned.append(c)
            continue

        # ── Normalize direction values ──
        if rtype == "direction":
            value = c["value"]
            if value in _VALID_DIRECTION_VALUES:
                cleaned.append(c)
                continue
            # Try Chinese mapping
            for zh, en in _CHINESE_DIRECTION_MAP.items():
                if zh in value:
                    c = {**c, "value": en}
                    fixed += 1
                    cleaned.append(c)
                    break
            else:
                # Unparseable direction value — drop
                removed += 1
            continue

        # Other relation types: keep as-is
        cleaned.append(c)

    if fixed or removed or dangling:
        logger.info(
            "Constraint cleaning: fixed %d, removed %d, dangling %d, kept %d",
            fixed, removed, dangling, len(cleaned),
        )
    return cleaned


# ── Direction opposites for contradiction detection ──
_DIRECTION_OPPOSITES: dict[str, str] = {
    "north_of": "south_of", "south_of": "north_of",
    "east_of": "west_of", "west_of": "east_of",
    "northeast_of": "southwest_of", "southwest_of": "northeast_of",
    "northwest_of": "southeast_of", "southeast_of": "northwest_of",
}

# 4 cardinal directions used for transitive inference (diagonal excluded)
_CARDINAL_DIRECTIONS = {"north_of", "south_of", "east_of", "west_of"}

# Tier rank for tier-gap filtering
_TIER_RANK: dict[str, int] = {
    "world": 0, "continent": 1, "kingdom": 2, "region": 3,
    "city": 4, "site": 5, "building": 6,
}


# PRC geographic knowledge for parent-vote guards (see _PRC_PROVINCES in
# world_structure_agent — kept in sync here for the visualization layer).
_PRC_MUNICIPALITY_NAMES = frozenset({
    "北京", "北京市", "上海", "上海市", "天津", "天津市", "重庆", "重庆市",
})
_PRC_PROVINCE_NAMES = frozenset({
    "河北", "河北省", "河南", "河南省", "山东", "山东省", "山西", "山西省",
    "陕西", "陕西省", "甘肃", "甘肃省", "青海", "青海省", "辽宁", "辽宁省",
    "吉林", "吉林省", "黑龙江", "黑龙江省", "江苏", "江苏省", "浙江", "浙江省",
    "安徽", "安徽省", "江西", "江西省", "福建", "福建省", "湖南", "湖南省",
    "湖北", "湖北省", "广东", "广东省", "海南", "海南省", "四川", "四川省",
    "贵州", "贵州省", "云南", "云南省", "台湾", "台湾省",
    "内蒙古", "内蒙古自治区", "广西", "广西壮族自治区", "西藏", "西藏自治区",
    "宁夏", "宁夏回族自治区", "新疆", "新疆维吾尔自治区",
})


def _is_prc_municipality(name: str) -> bool:
    return name in _PRC_MUNICIPALITY_NAMES


def _is_prc_province(name: str) -> bool:
    return name in _PRC_PROVINCE_NAMES


# Space-signal keywords: only these justify a cosmic-scale canvas.
_SPACE_SIGNAL_KEYWORDS = (
    "星系", "恒星", "宇宙", "太空", "星域", "银河", "星球", "星际",
    "行星", "太阳系",
)


def _effective_spatial_scale(
    ws_scale: str | None,
    locations: list[dict],
    layer_id: str | None = None,
    ws_layer_scales: dict | None = None,
) -> str | None:
    """Deterministic spatial-scale correction.

    The LLM world-structure pass routinely labels modern realistic novels as
    "cosmic" (黄金时代/涅朵奇卡 both got cosmic), blowing the canvas up to
    8000×4500 and scattering nodes into a meaningless star chart. Guard: a
    cosmic scale is only trusted when space-like locations actually exist;
    otherwise the scale is re-inferred from the highest tier present.
    """
    if layer_id and layer_id != "overworld" and (ws_layer_scales or {}).get(layer_id):
        return ws_layer_scales[layer_id]

    if ws_scale == "cosmic":
        any_space = any(
            kw in (loc.get("name", "") + loc.get("type", ""))
            for loc in locations
            for kw in _SPACE_SIGNAL_KEYWORDS
        )
        if not any_space:
            ws_scale = None  # LLM mislabel — re-infer from tiers

    if ws_scale:
        return ws_scale

    tiers = {loc.get("tier", "") for loc in locations}
    if "world" in tiers or "continent" in tiers or "kingdom" in tiers:
        return "national"
    if "region" in tiers:
        return "national"
    if "city" in tiers:
        return "city"
    return "district"


def _enhance_constraints(
    spatial_constraints: list[dict],
    trajectories: dict[str, list[dict]],
    locations: list[dict],
    completed_relations: list[dict] | None = None,
) -> list[dict]:
    """Enhance spatial constraints with trajectory-implied adjacency and transitive direction inference.

    Phase A (no LLM, < 1 second):
    1. Trajectory travel_sequence: consecutive chapter character movement → adjacent constraint
    2. Transitive direction inference: A north B, B north C → A north C (chain ≤ 2)
    3. Inject completed_spatial_relations from WorldStructure (Phase B results)

    Priority: existing (chapter-extracted) > completed (Phase B) > inferred (Phase A)
    """
    existing_keys: set[tuple[str, str, str]] = {
        (c["source"], c["target"], c["relation_type"]) for c in spatial_constraints
    }
    # Also track (source, target) pairs for any relation type
    existing_pairs: set[tuple[str, str]] = {
        (c["source"], c["target"]) for c in spatial_constraints
    }
    existing_pairs |= {(c["target"], c["source"]) for c in spatial_constraints}

    loc_tier: dict[str, str] = {loc["name"]: loc.get("tier", "city") for loc in locations}
    loc_parent: dict[str, str | None] = {loc["name"]: loc.get("parent") for loc in locations}
    loc_set: set[str] = {loc["name"] for loc in locations}

    added_travel = 0
    added_transitive = 0
    added_completed = 0

    # ── 1. Inject completed_spatial_relations (Phase B, higher priority than Phase A inferred) ──
    if completed_relations:
        for rel in completed_relations:
            key = (rel["source"], rel["target"], rel["relation_type"])
            if key not in existing_keys:
                spatial_constraints.append(rel)
                existing_keys.add(key)
                existing_pairs.add((rel["source"], rel["target"]))
                existing_pairs.add((rel["target"], rel["source"]))
                added_completed += 1

    # ── 2. Trajectory travel_sequence constraints ──
    def _has_common_ancestor(a: str, b: str, depth: int = 3) -> bool:
        """Check if a and b share a common ancestor within `depth` levels."""
        ancestors_a: set[str] = set()
        cur = a
        for _ in range(depth):
            p = loc_parent.get(cur)
            if not p:
                break
            ancestors_a.add(p)
            cur = p
        cur = b
        for _ in range(depth):
            p = loc_parent.get(cur)
            if not p:
                break
            if p in ancestors_a:
                return True
            cur = p
        # Both rootless → trivially share "no parent" ancestor
        if not loc_parent.get(a) and not loc_parent.get(b):
            return True
        return False

    for _person, path in trajectories.items():
        if len(path) < 2:
            continue
        for i in range(len(path) - 1):
            loc_a = path[i]["location"]
            loc_b = path[i + 1]["location"]
            if loc_a == loc_b:
                continue
            if loc_a not in loc_set or loc_b not in loc_set:
                continue
            # Non-consecutive chapters → skip (teleport, not travel)
            ch_gap = abs(path[i + 1]["chapter"] - path[i]["chapter"])
            if ch_gap > 1:
                continue
            # Tier gap check: only same tier or adjacent tiers
            tier_a = _TIER_RANK.get(loc_tier.get(loc_a, "city"), 4)
            tier_b = _TIER_RANK.get(loc_tier.get(loc_b, "city"), 4)
            if abs(tier_a - tier_b) > 1:
                continue
            # Common ancestor check
            if not _has_common_ancestor(loc_a, loc_b):
                continue
            # Don't overwrite existing constraints
            key = (loc_a, loc_b, "travel_sequence")
            rev_key = (loc_b, loc_a, "travel_sequence")
            if key in existing_keys or rev_key in existing_keys:
                continue
            spatial_constraints.append({
                "source": loc_a,
                "target": loc_b,
                "relation_type": "travel_sequence",
                "value": "travel_implied",
                "confidence": "medium",
                "confidence_score": 0.6,
                "source_type": "trajectory",
            })
            existing_keys.add(key)
            existing_pairs.add((loc_a, loc_b))
            existing_pairs.add((loc_b, loc_a))
            added_travel += 1

    # ── 3. Transitive direction inference (chain ≤ 2, cardinal only) ──
    # Build directed graph: (source, direction) → [targets]
    dir_graph: dict[str, dict[str, list[str]]] = {}  # source → {direction → [targets]}
    dir_confidence: dict[tuple[str, str, str], str] = {}  # (src, tgt, dir) → confidence

    for c in spatial_constraints:
        if c["relation_type"] == "direction" and c.get("value") in _CARDINAL_DIRECTIONS:
            src, tgt, direction = c["source"], c["target"], c["value"]
            dir_graph.setdefault(src, {}).setdefault(direction, []).append(tgt)
            dir_confidence[(src, tgt, direction)] = c.get("confidence", "medium")

    # One-hop transitive: A →dir→ B →dir→ C ⇒ A →dir→ C
    for a, dir_targets in dir_graph.items():
        for direction, b_list in dir_targets.items():
            for b in b_list:
                b_targets = dir_graph.get(b, {}).get(direction, [])
                for c in b_targets:
                    if c == a:
                        continue
                    key = (a, c, "direction")
                    if key in existing_keys:
                        continue
                    # Check for contradiction: if C→A exists in opposite direction, skip
                    opposite = _DIRECTION_OPPOSITES.get(direction)
                    rev_key = (c, a, "direction")
                    is_contradiction = False
                    if rev_key in existing_keys:
                        for ec in spatial_constraints:
                            if ec["source"] == c and ec["target"] == a and ec["relation_type"] == "direction":
                                if ec.get("value") == opposite:
                                    is_contradiction = True
                                    break
                    if is_contradiction:
                        continue
                    # Confidence decay: high→medium, medium→low, low→skip
                    src_conf_ab = dir_confidence.get((a, b, direction), "medium")
                    src_conf_bc = dir_confidence.get((b, c, direction), "medium")
                    min_conf = min(
                        _CONFIDENCE_RANK.get(src_conf_ab, 1),
                        _CONFIDENCE_RANK.get(src_conf_bc, 1),
                    )
                    if min_conf <= 1:
                        continue  # source too weak to infer
                    new_conf = "medium" if min_conf >= 3 else "low"

                    spatial_constraints.append({
                        "source": a,
                        "target": c,
                        "relation_type": "direction",
                        "value": direction,
                        "confidence": new_conf,
                        "confidence_score": 0.6 if new_conf == "medium" else 0.3,
                        "source_type": "transitive",
                    })
                    existing_keys.add(key)
                    added_transitive += 1

    if added_travel or added_transitive or added_completed:
        logger.info(
            "Constraint enhancement: +%d travel_sequence, +%d transitive, +%d completed",
            added_travel, added_transitive, added_completed,
        )
    return spatial_constraints


_map_cache: dict[str, tuple[float, dict]] = {}  # key → (timestamp, data)
_MAP_CACHE_TTL = 300  # 5 minutes

async def get_map_data(
    novel_id: str, chapter_start: int, chapter_end: int,
    layer_id: str | None = None,
) -> dict:
    import time as _time
    cache_key = f"{novel_id}:{chapter_start}:{chapter_end}:{layer_id or ''}"
    if cache_key in _map_cache:
        ts, cached = _map_cache[cache_key]
        if _time.time() - ts < _MAP_CACHE_TTL:
            return cached

    facts = await _load_facts_in_range(novel_id, chapter_start, chapter_end)

    loc_info: dict[str, dict] = {}
    loc_chapters: dict[str, set[int]] = defaultdict(set)
    trajectories: dict[str, list[dict]] = defaultdict(list)
    # Spatial constraint aggregation: (source, target, relation_type) -> best entry
    constraint_map: dict[tuple[str, str, str], dict] = {}

    # Track the "best" role per location: setting > boundary > referenced > None
    _ROLE_PRIORITY = {"setting": 3, "boundary": 2, "referenced": 1}
    loc_role: dict[str, str | None] = {}

    for fact in facts:
        ch = fact.chapter_id

        for loc in fact.locations:
            loc_chapters[loc.name].add(ch)
            # Deterministic guard: a PRC municipality can never be contained
            # inside a province (北京 ⊄ 河北). LLM extraction repeats this
            # error across chapters; drop the parent at the source.
            raw_parent = loc.parent
            if raw_parent and _is_prc_municipality(loc.name) and _is_prc_province(raw_parent):
                raw_parent = None
            if loc.name not in loc_info:
                loc_info[loc.name] = {
                    "name": loc.name,
                    "type": loc.type,
                    "parent": raw_parent,
                }
            elif raw_parent and not loc_info[loc.name]["parent"]:
                loc_info[loc.name]["parent"] = raw_parent
            # Upgrade role to most significant seen
            new_role = loc.role
            if new_role:
                cur = loc_role.get(loc.name)
                if cur is None or _ROLE_PRIORITY.get(new_role, 0) > _ROLE_PRIORITY.get(cur, 0):
                    loc_role[loc.name] = new_role

        # Build trajectories from characters' locations_in_chapter
        for char in fact.characters:
            for loc_name in char.locations_in_chapter:
                trajectories[char.name].append({
                    "location": loc_name,
                    "chapter": ch,
                })

        # Aggregate spatial relationships
        for sr in fact.spatial_relationships:
            key = (sr.source, sr.target, sr.relation_type)
            new_rank = _CONFIDENCE_RANK.get(sr.confidence, 1)
            existing = constraint_map.get(key)
            if existing is None or new_rank > _CONFIDENCE_RANK.get(existing["confidence"], 1):
                constraint_map[key] = {
                    "source": sr.source,
                    "target": sr.target,
                    "relation_type": sr.relation_type,
                    "value": sr.value,
                    "confidence": sr.confidence,
                    "narrative_evidence": sr.narrative_evidence,
                    "distance_class": sr.distance_class,
                    "confidence_score": sr.confidence_score,
                    "waypoints": sr.waypoints,
                }

    # Calculate hierarchy levels
    def get_level(name: str, visited: set[str] | None = None) -> int:
        if visited is None:
            visited = set()
        if name in visited:
            return 0
        visited.add(name)
        info = loc_info.get(name)
        if not info or not info["parent"]:
            return 0
        return 1 + get_level(info["parent"], visited)

    # Pre-load tier/icon maps from WorldStructure (loaded later, but we need a ref)
    # We'll populate these after ws is loaded; for now default to empty
    _tier_map: dict[str, str] = {}
    _icon_map: dict[str, str] = {}

    locations = [
        {
            "id": name,
            "name": name,
            "type": info["type"],
            "parent": info["parent"],
            "level": get_level(name),
            "mention_count": len(loc_chapters.get(name, set())),
            "tier": "city",     # placeholder, updated after ws load
            "icon": "generic",  # placeholder, updated after ws load
            "role": loc_role.get(name),
        }
        for name, info in loc_info.items()
    ]
    locations.sort(key=lambda l: (-l["mention_count"], l["name"]))

    # Deduplicate trajectories
    for person in list(trajectories.keys()):
        seen = set()
        unique = []
        for entry in trajectories[person]:
            key = (entry["location"], entry["chapter"])
            if key not in seen:
                seen.add(key)
                unique.append(entry)
        trajectories[person] = unique

    # Inject travel_path waypoints into trajectories.
    # If character moves A→C and a travel_path exists A→C with waypoints=[B],
    # insert B between A and C so the animation shows the full route.
    travel_paths: dict[tuple[str, str], list[str]] = {}
    for c in constraint_map.values():
        if c["relation_type"] == "travel_path" and c.get("waypoints"):
            travel_paths[(c["source"], c["target"])] = c["waypoints"]
            # Also store reverse direction with reversed waypoints
            travel_paths[(c["target"], c["source"])] = list(reversed(c["waypoints"]))

    if travel_paths:
        for person in list(trajectories.keys()):
            entries = trajectories[person]
            if len(entries) < 2:
                continue
            enriched: list[dict] = [entries[0]]
            for i in range(1, len(entries)):
                prev_loc = entries[i - 1]["location"]
                curr_loc = entries[i]["location"]
                wps = travel_paths.get((prev_loc, curr_loc))
                if wps:
                    # Interpolate chapter numbers for waypoints
                    ch_prev = entries[i - 1]["chapter"]
                    ch_curr = entries[i]["chapter"]
                    for wi, wp in enumerate(wps):
                        # Only insert if waypoint is a known location
                        if wp in loc_info:
                            frac = (wi + 1) / (len(wps) + 1)
                            wp_ch = int(ch_prev + frac * (ch_curr - ch_prev))
                            enriched.append({"location": wp, "chapter": wp_ch, "waypoint": True})
                enriched.append(entries[i])
            trajectories[person] = enriched

    # Limit trajectories: only keep characters with meaningful movement (≥2 unique locations)
    # This prevents sending thousands of single-location entries that bloat the response
    trajectories = {
        person: entries
        for person, entries in trajectories.items()
        if len({e["location"] for e in entries}) >= 2
    }

    spatial_constraints = list(constraint_map.values())

    # Clean up common LLM extraction errors
    spatial_constraints = _clean_spatial_constraints(spatial_constraints, locations)

    # Build first-chapter-appearance map for narrative axis
    first_chapter_map: dict[str, int] = {}
    for name, chs in loc_chapters.items():
        if chs:
            first_chapter_map[name] = min(chs)

    # ── Load WorldStructure ──
    region_boundaries: list[dict] = []
    location_region_bounds: dict[str, tuple[float, float, float, float]] = {}
    layer_layouts: dict[str, list[dict]] = {}
    ws = None
    ws_summary: dict | None = None
    portals_response: list[dict] = []

    try:
        ws = await world_structure_store.load(novel_id)
        if ws is not None:
            # Normalize variant location names in WorldStructure maps so they
            # match the canonical forms used in region definitions (e.g.,
            # 南瞻部洲 → 南赡部洲 matches the overworld region).
            if _LOCATION_NAME_NORMALIZE:
                for variant, canonical in _LOCATION_NAME_NORMALIZE.items():
                    # Fix location_region_map: variant key → remap to canonical region
                    if variant in ws.location_region_map:
                        # If canonical region exists, point variant there
                        overworld_region_names = set()
                        for layer in ws.layers:
                            if layer.layer_id == "overworld":
                                overworld_region_names = {r.name for r in layer.regions}
                                break
                        if canonical in overworld_region_names:
                            ws.location_region_map[variant] = canonical

            # Update location tier/icon from WorldStructure (with heuristic fallback)
            _tier_map = ws.location_tiers if ws else {}
            _icon_map = ws.location_icons if ws else {}
            for loc in locations:
                name = loc["name"]
                loc_type = loc.get("type", "")
                parent = loc.get("parent")
                level = loc.get("level", 0)
                # LLM tier is only a fallback: deterministic suffix/type rules
                # (inside classify_tier) outrank it.
                tier = _classify_tier(
                    ws, name, loc_type, parent, level,
                    llm_tier=_tier_map.get(name, ""),
                )
                loc["tier"] = tier
                icon = _icon_map.get(name, "")
                if not icon or icon == "generic":
                    icon = _classify_icon(name, loc_type)
                loc["icon"] = icon

            # ws 只补空缺（原为无条件覆盖 —— 会把"饭店在桥里"这类算法错边盖到抽取结果上）
            if ws.location_parents:
                for loc in locations:
                    authoritative = ws.location_parents.get(loc["name"])
                    if authoritative and not loc.get("parent"):
                        # Deterministic guard: a PRC municipality can never be
                        # contained inside a province (北京 ⊄ 河北). The voting
                        # layer routinely invents such parents.
                        if _is_prc_municipality(loc["name"]) and _is_prc_province(authoritative):
                            continue
                        loc["parent"] = authoritative

            # Override parents with user-locked parents (highest priority)
            try:
                locked_parents = await _load_locked_parents(novel_id)
                if locked_parents:
                    for loc in locations:
                        locked_p = locked_parents.get(loc["name"])
                        if locked_p is not None:
                            loc["parent"] = locked_p
                            loc["locked"] = True
            except Exception:
                logger.warning("Failed to load locked parents", exc_info=True)

            # Recalculate hierarchy levels with updated parents
            if ws.location_parents:
                # Rebuild loc_info parents first
                for loc in locations:
                    if loc["name"] in loc_info:
                        loc_info[loc["name"]]["parent"] = loc["parent"]
                for loc in locations:
                    loc["level"] = get_level(loc["name"])

            # Build world_structure summary for API response
            ws_summary = _build_ws_summary(ws)
            # geo_type 缺失（老数据）：后台回填，下次请求生效
            if getattr(ws, "geo_type", None) is None and (ws.location_tiers or ws.location_layer_map):
                _schedule_geo_type_backfill(novel_id, ws)

            # Build portals response
            for p in ws.portals:
                target_layer_name = ""
                for layer in ws.layers:
                    if layer.layer_id == p.target_layer:
                        target_layer_name = layer.name
                        break
                portals_response.append({
                    "name": p.name,
                    "source_layer": p.source_layer,
                    "source_location": p.source_location,
                    "target_layer": p.target_layer,
                    "target_layer_name": target_layer_name,
                    "target_location": p.target_location,
                    "is_bidirectional": p.is_bidirectional,
                })

            # Auto-generate portal entries for merged layers (≤1 location)
            _existing_portal_targets = {p["target_layer"] for p in portals_response}
            for layer_info in ws_summary["layers"]:
                if not layer_info.get("merged"):
                    continue
                if layer_info["layer_id"] in _existing_portal_targets:
                    continue  # already has a portal
                if layer_info["location_count"] < 1:
                    continue
                # Find the single location in this layer
                loc_name = next(
                    (name for name, lid in ws.location_layer_map.items()
                     if lid == layer_info["layer_id"]),
                    None,
                )
                if loc_name:
                    portals_response.append({
                        "name": f"进入{layer_info['name']}",
                        "source_layer": "overworld",
                        "source_location": loc_name,
                        "target_layer": layer_info["layer_id"],
                        "target_layer_name": layer_info["name"],
                        "target_location": loc_name,
                        "is_bidirectional": True,
                    })

            # Get regions from the active layer (default: overworld)
            target_layer_id = layer_id or "overworld"
            active_regions = []
            for layer_obj in ws.layers:
                if layer_obj.layer_id == target_layer_id and layer_obj.regions:
                    active_regions = [
                        {
                            "name": r.name,
                            "cardinal_direction": r.cardinal_direction,
                            "region_type": r.region_type,
                        }
                        for r in layer_obj.regions
                    ]
                    break

            if active_regions:
                # Cap regions for display: if too many, keep top N by location count
                MAX_DISPLAY_REGIONS = 30
                if len(active_regions) > MAX_DISPLAY_REGIONS:
                    # Count locations per region
                    region_loc_counts: dict[str, int] = {}
                    for loc_name_r, region_name_r in ws.location_region_map.items():
                        region_loc_counts[region_name_r] = region_loc_counts.get(region_name_r, 0) + 1
                    active_regions.sort(
                        key=lambda r: region_loc_counts.get(r["name"], 0), reverse=True,
                    )
                    logger.info(
                        "Capping display regions from %d to %d",
                        len(active_regions), MAX_DISPLAY_REGIONS,
                    )
                    active_regions = active_regions[:MAX_DISPLAY_REGIONS]

                # Dynamic canvas size for region layout (scale-corrected)
                _eff_scale_regions = _effective_spatial_scale(
                    ws.spatial_scale if ws else None, locations,
                )
                _ws_cw, _ws_ch = SPATIAL_SCALE_CANVAS.get(
                    _eff_scale_regions or "", (CANVAS_WIDTH, CANVAS_HEIGHT)
                )
                region_layout = _layout_regions(active_regions, canvas_width=_ws_cw, canvas_height=_ws_ch)

                # Generate Voronoi polygon boundaries
                voronoi_result = generate_voronoi_boundaries(region_layout, canvas_width=_ws_cw, canvas_height=_ws_ch)

                # Build region_boundaries for API response (polygon + center)
                for rname, rdata in voronoi_result.items():
                    region_boundaries.append({
                        "region_name": rname,
                        "color": rdata["color"],
                        "polygon": [list(p) for p in rdata["polygon"]],
                        "center": list(rdata["center"]),
                    })

                # Map locations to their region bounds (still use rectangular bounds for solver)
                for loc_name, region_name in ws.location_region_map.items():
                    if region_name in region_layout:
                        location_region_bounds[loc_name] = region_layout[region_name]["bounds"]
    except Exception:
        logger.warning("Failed to load WorldStructure for region layout", exc_info=True)

    # ── Phase A: Constraint enhancement (no LLM, real-time) ──
    _completed_rels = ws.completed_spatial_relations if ws else None
    spatial_constraints = _enhance_constraints(
        spatial_constraints, dict(trajectories), locations,
        completed_relations=_completed_rels,
    )

    # ── Layout computation with caching ──
    _ws_scale_for_hash = _effective_spatial_scale(
        ws.spatial_scale if ws else None, locations,
    )
    _cw_hash, _ch_hash = SPATIAL_SCALE_CANVAS.get(
        _ws_scale_for_hash or "", (CANVAS_WIDTH, CANVAS_HEIGHT)
    )
    ch_hash = compute_chapter_hash(chapter_start, chapter_end, _cw_hash, _ch_hash)
    target_layer = layer_id or "overworld"

    # Raw geo coordinates for Leaflet frontend (populated by geographic branch)
    geo_coords_raw: dict[str, dict[str, float]] | None = None

    # Try layer-level cache first
    cached_layer = await _load_cached_layer_layout(novel_id, target_layer, ch_hash)
    # Invalidate stale cache: if world_structure says geographic but cache says otherwise.
    # Also handle historical/wuxia genre override: geo_type may be cached as "fantasy"
    # but the genre override will upgrade it to "mixed".
    _effective_geo_type = ws.geo_type if ws else None
    if (
        _effective_geo_type
        and _effective_geo_type not in ("realistic", "mixed")
        and ws
        and ws.novel_genre_hint
        and ws.novel_genre_hint.lower() in ("historical", "wuxia")
    ):
        _effective_geo_type = "mixed"
    if (
        cached_layer is not None
        and target_layer == "overworld"
        and ws and _effective_geo_type in ("realistic", "mixed")
        and cached_layer["layout_mode"] != "geographic"
    ):
        logger.info("Invalidating stale overworld cache (geo_type=%s/%s but cached as %s)",
                     ws.geo_type, _effective_geo_type, cached_layer["layout_mode"])
        cached_layer = None
    satisfaction: dict | None = None  # populated only by constraint solver path
    if cached_layer is not None:
        layout_data = cached_layer["layout"]
        layout_mode = cached_layer["layout_mode"]
        # Check if terrain.png exists on disk for non-geographic modes
        terrain_png = Path(DATA_DIR) / "maps" / novel_id / "terrain.png"
        terrain_url = f"/api/novels/{novel_id}/map/terrain" if (
            layout_mode != "geographic" and terrain_png.is_file()
        ) else None
        # Restore geo_coords for cached geographic layouts (coords are not in cache)
        if layout_mode == "geographic" and target_layer == "overworld" and ws:
            try:
                all_names = [loc["name"] for loc in locations]
                loc_parent_map = {
                    loc["name"]: loc.get("parent")
                    for loc in locations
                }
                _scope, _gtype, _resolver, resolved = await geo_auto_resolve(
                    ws.novel_genre_hint, all_names, all_names, loc_parent_map,
                    known_geo_type=ws.geo_type,
                )
                if resolved:
                    geo_coords_raw = {
                        name: {"lat": coord[0], "lng": coord[1]}
                        for name, coord in resolved.items()
                    }
                    # Also estimate geo_coords for unresolved locations
                    resolved_names = set(resolved.keys())
                    unresolved_names = [
                        loc["name"] for loc in locations
                        if loc["name"] not in resolved_names
                    ]
                    if unresolved_names:
                        estimated = place_unresolved_geo_coords(
                            unresolved_names, resolved, loc_parent_map,
                        )
                        for name, (lat, lng) in estimated.items():
                            geo_coords_raw[name] = {"lat": lat, "lng": lng}
            except Exception:
                logger.warning("Failed to restore geo_coords from cache", exc_info=True)
    else:
        # ── Geographic layout: real-world coordinates via GeoNames ──
        # Only attempt for overworld layer (sub-layers are fictional internal spaces)
        geo_resolved = False
        if ws and target_layer == "overworld":
            try:
                all_names = [loc["name"] for loc in locations]
                major_names = [
                    loc["name"] for loc in locations
                    if loc.get("level", 0) <= 3
                ]
                loc_parent_map = {
                    loc["name"]: loc.get("parent")
                    for loc in locations
                }
                if ws.geo_type:
                    # Use cached geo_type — skip re-detection to avoid
                    # oscillation when chapter range changes the location subset.
                    # Pass through auto_resolve even for non-realistic types,
                    # because auto_resolve applies genre-based overrides
                    # (e.g., historical novels with cached "fantasy" → "mixed").
                    geo_scope, geo_type, resolver, resolved = await geo_auto_resolve(
                        ws.novel_genre_hint, all_names, major_names, loc_parent_map,
                        known_geo_type=ws.geo_type,
                    )
                    # Persist the (possibly overridden) geo_type back to cache
                    if geo_type != ws.geo_type:
                        ws.geo_type = geo_type
                        await world_structure_store.save(novel_id, ws)
                else:
                    # First-time detection — run full detection and persist
                    geo_scope, geo_type, resolver, resolved = await geo_auto_resolve(
                        ws.novel_genre_hint, all_names, major_names, loc_parent_map,
                    )
                    ws.geo_type = geo_type
                    await world_structure_store.save(novel_id, ws)

                if resolver and resolved and geo_type in ("realistic", "mixed"):
                    # Guard: for "mixed" novels, if too few locations actually
                    # resolve to real coordinates, the geographic layout is
                    # misleading (fictional locations cluster near the few real
                    # ones). Fall back to hierarchy layout instead.
                    # Historical/wuxia/adventure novels use a lower threshold
                    # because they have many micro-locations that dilute the ratio.
                    # Default 0.15 is lenient: geo_type=mixed already confirms
                    # real-world signal from detect_geo_type().
                    if geo_type == "mixed":
                        resolve_ratio = len(resolved) / max(len(all_names), 1)
                        genre = (ws.novel_genre_hint or "").lower() if ws else ""
                        min_ratio = 0.10 if genre in ("historical", "wuxia", "realistic", "adventure") else 0.15
                        if resolve_ratio < min_ratio:
                            logger.info(
                                "geo_type=mixed but only %d/%d (%.0f%%) locations "
                                "resolved (min %.0f%%) — falling back to hierarchy layout",
                                len(resolved), len(all_names), resolve_ratio * 100,
                                min_ratio * 100,
                            )
                            resolver, resolved = None, None

                if resolver and resolved and geo_type in ("realistic", "mixed"):
                    # Store raw lat/lng for Leaflet frontend
                    geo_coords_raw = {
                        name: {"lat": coord[0], "lng": coord[1]}
                        for name, coord in resolved.items()
                    }
                    layout_data = resolver.project_to_canvas(
                        resolved, locations, _cw_hash, _ch_hash,
                    )

                    # Place unresolved names near their resolved neighbors
                    resolved_names = set(resolved.keys())
                    unresolved_names = [
                        loc["name"] for loc in locations
                        if loc["name"] not in resolved_names
                    ]
                    if unresolved_names:
                        parent_map = {
                            loc["name"]: loc.get("parent")
                            for loc in locations
                        }
                        extra = place_unresolved_near_neighbors(
                            unresolved_names, layout_data, locations,
                            parent_map, _cw_hash, _ch_hash,
                        )
                        layout_data.extend(extra)

                        # Also estimate geo_coords for unresolved locations
                        # so GeoMap (Leaflet) can render them as markers
                        estimated = place_unresolved_geo_coords(
                            unresolved_names, resolved, parent_map,
                        )
                        for name, (lat, lng) in estimated.items():
                            geo_coords_raw[name] = {"lat": lat, "lng": lng}

                    layout_mode = "geographic"
                    terrain_url = None
                    geo_resolved = True

                    # Cache the geographic layout
                    await _save_cached_layer_layout(
                        novel_id, target_layer, ch_hash,
                        layout_data, "geographic",
                    )
            except Exception:
                logger.warning(
                    "Geographic layout failed, falling back to solver",
                    exc_info=True,
                )

        # ── Existing layout paths (layered / constraint solver) ──
        if not geo_resolved:
            if ws is not None and len(ws.layers) > 1:
                try:
                    user_overrides = await _load_user_overrides(novel_id)
                    ws_dict = ws.model_dump()
                    layer_layouts = await asyncio.to_thread(
                        compute_layered_layout,
                        ws_dict, locations, spatial_constraints,
                        user_overrides, first_chapter_map,
                        spatial_scale=ws.spatial_scale,
                    )
                    # Cache each layer
                    for lid, litems in layer_layouts.items():
                        await _save_cached_layer_layout(
                            novel_id, lid, ch_hash, litems, "layered",
                        )
                except Exception:
                    logger.warning("Layered layout computation failed", exc_info=True)

                # Get the requested layer's data
                layout_data = layer_layouts.get(target_layer, [])
                layout_mode = "layered" if layout_data else "hierarchy"
                # Generate terrain for layered mode too
                terrain_url = None
                if layout_data and len(layout_data) >= 3:
                    layer_coords = {
                        item["name"]: (item["x"], item["y"])
                        for item in layout_data
                        if not item.get("is_portal")
                    }
                    if len(layer_coords) >= 3:
                        t_path = await asyncio.to_thread(
                            generate_terrain, locations, layer_coords, novel_id
                        )
                        terrain_url = f"/api/novels/{novel_id}/map/terrain" if t_path else None
            else:
                # Global solve (backward compatible path)
                layout_data, layout_mode, terrain_url, satisfaction = await _compute_or_load_layout(
                    novel_id, ch_hash, locations, spatial_constraints,
                    first_chapter_map,
                    location_region_bounds=location_region_bounds,
                )

    # ── Revealed location names for fog of war ──
    revealed_names: list[str] = []
    try:
        analyzed_first, _ = await get_analyzed_range(novel_id)
        if analyzed_first > 0 and chapter_start > analyzed_first:
            earlier_names = await _get_earlier_location_names(
                novel_id, analyzed_first, chapter_start,
            )
            active_names = {loc["name"] for loc in locations}
            revealed_names = sorted(earlier_names - active_names)
    except Exception:
        logger.warning("Failed to load revealed location names", exc_info=True)

    # ── Geography context: location descriptions + spatial evidence ──
    geo_context: list[dict] = []
    for fact in facts:
        entries: list[dict] = []
        for loc in fact.locations:
            if loc.description:
                entries.append({
                    "type": "location",
                    "name": loc.name,
                    "text": loc.description,
                })
        for sr in fact.spatial_relationships:
            if sr.narrative_evidence:
                entries.append({
                    "type": "spatial",
                    "name": f"{sr.source} → {sr.target}",
                    "text": sr.narrative_evidence,
                })
        if entries:
            geo_context.append({"chapter": fact.chapter_id, "entries": entries})

    # ── Detect location/direction/distance conflicts (reuse loaded facts, no extra DB query) ──
    location_conflicts: list[dict] = []
    try:
        parsed_for_conflicts = [
            (f.chapter_id, f.model_dump()) for f in facts
        ]
        alias_map = await build_alias_map(novel_id)
        raw_conflicts = _detect_location_conflicts(parsed_for_conflicts)
        raw_conflicts.extend(_detect_direction_conflicts(parsed_for_conflicts, alias_map))
        raw_conflicts.extend(_detect_distance_conflicts(parsed_for_conflicts, alias_map))
        location_conflicts = [c.to_dict() for c in raw_conflicts]
    except Exception:
        logger.warning("Failed to detect location conflicts for map", exc_info=True)

    # Compute canvas_size for API response (per-layer scale if available)
    _ws_scale = ws.spatial_scale if ws else None
    _effective_scale = _effective_spatial_scale(
        _ws_scale, locations, layer_id=layer_id,
        ws_layer_scales=ws.layer_spatial_scales if ws else None,
    )
    _resp_cw, _resp_ch = SPATIAL_SCALE_CANVAS.get(
        _effective_scale or "", (CANVAS_WIDTH, CANVAS_HEIGHT)
    ) if ws else (CANVAS_WIDTH, CANVAS_HEIGHT)

    # Generate landmass contours FIRST (river generation needs land_mask)
    # Note: generate for overworld layer too (layer_id == "overworld" or None)
    # Skip for underwater layers (no land masses under water)
    _is_overworld_like = not layer_id or layer_id == "overworld"
    _is_underwater = False
    if ws and layer_id:
        for _layer_obj in ws.layers:
            if _layer_obj.layer_id == layer_id and _layer_obj.layer_type == LayerType.underwater:
                _is_underwater = True
                break
    landmass_result: dict = {}
    roads: list[dict] = []
    if layout_mode != "geographic" and len(layout_data) >= 3 and _is_overworld_like and not _is_underwater:
        _lrm = ws.location_region_map if ws else None
        try:
            landmass_result = generate_landmasses(
                locations, layout_data, novel_id,
                canvas_width=_resp_cw, canvas_height=_resp_ch,
                location_region_map=_lrm,
            )
        except Exception:
            logger.warning("Failed to generate landmasses", exc_info=True)

    # ── Snap sea-orphan locations to nearest land ──
    # After landmass generation, some unconstrained locations may visually sit
    # in the ocean. Snap non-ocean locations back to the nearest land cell.
    if landmass_result and "_land_mask" in landmass_result:
        _snap_count = _snap_sea_orphans_to_land(
            layout_data, locations, landmass_result, spatial_constraints,
        )
        if _snap_count:
            logger.info("Snapped %d sea-orphan locations to nearest land", _snap_count)
            # Regenerate landmass only if significant snaps occurred (>= 3)
            # to cover new positions. Minor snaps are already near land.
            if _snap_count >= 3:
                try:
                    landmass_result = generate_landmasses(
                        locations, layout_data, novel_id,
                        canvas_width=_resp_cw, canvas_height=_resp_ch,
                        location_region_map=_lrm,
                    )
                    logger.debug("Regenerated landmasses after sea-orphan snap")
                except Exception:
                    logger.warning("Failed to regenerate landmasses after snap", exc_info=True)

    # Generate river network AFTER landmasses (clip rivers to land)
    rivers: list[dict] = []
    if layout_mode != "geographic" and len(layout_data) >= 3 and _is_overworld_like:
        # Pass land_mask so rivers terminate at coastline
        _land_mask_info = None
        if "_land_mask" in landmass_result:
            _land_mask_info = {
                "_land_mask": landmass_result["_land_mask"],
                "_cell_size": landmass_result["_cell_size"],
            }
        rivers = generate_rivers(
            locations, layout_data, novel_id,
            canvas_width=_resp_cw, canvas_height=_resp_ch,
            land_mask_info=_land_mask_info,
        )
        roads = generate_roads(locations, layout_data, land_mask_info=_land_mask_info)

    # ── Fill missing layout coordinates ──
    # Some locations (sub-sites, buildings) may not get layout positions from
    # the layout engine. Assign them coordinates near their parent using
    # sunflower-seed angular distribution for organic spread.
    _layout_map = {item["name"]: item for item in layout_data}
    _loc_map = {loc["name"]: loc for loc in locations}
    _missing = [loc for loc in locations if loc["name"] not in _layout_map]

    if _missing:
        import math as _math
        _golden_angle = _math.pi * (3 - _math.sqrt(5))  # ~137.5°
        # Group missing locations by their nearest ancestor that has coords
        _parent_children: dict[str, list[dict]] = {}
        for loc in _missing:
            # Walk up parent chain to find an ancestor with layout coords
            ancestor = loc.get("parent")
            visited: set[str] = set()
            while ancestor and ancestor not in _layout_map and ancestor not in visited:
                visited.add(ancestor)
                p = _loc_map.get(ancestor)
                ancestor = p.get("parent") if p else None
            if ancestor and ancestor in _layout_map:
                _parent_children.setdefault(ancestor, []).append(loc)

        for parent_name, children in _parent_children.items():
            p_item = _layout_map[parent_name]
            px, py = p_item["x"], p_item["y"]
            base_r = 60  # base radius for child placement
            for i, child in enumerate(children):
                angle = _golden_angle * i
                r = base_r + 15 * (i // 6)  # expand radius for many children
                cx = px + r * _math.cos(angle)
                cy = py + r * _math.sin(angle)
                new_item = {
                    "name": child["name"],
                    "x": round(cx, 1),
                    "y": round(cy, 1),
                    "level": p_item.get("level", 0) + 1,
                }
                layout_data.append(new_item)
                _layout_map[child["name"]] = new_item

        if _missing:
            logger.debug(
                "Filled %d/%d missing layout positions via parent fallback",
                len(_missing) - len([l for l in locations if l["name"] not in _layout_map]),
                len(_missing),
            )

    # Add placement_confidence to each location
    constrained_names: set[str] = set()
    if satisfaction and "constrained_location_names" in satisfaction:
        constrained_names = set(satisfaction["constrained_location_names"])
    for loc in locations:
        loc["placement_confidence"] = "constrained" if loc["name"] in constrained_names else "unconstrained"

    # ── Space theme detection (per-layer) ──────────────
    # Space theme only for cosmic layers, NOT for overworld (earth surface).
    _SPACE_LAYER_IDS = {"galaxy", "solarsystem", "trisolaris", "trisolaris-game"}
    space_theme = bool(layer_id and layer_id in _SPACE_LAYER_IDS)

    result: dict = {
        "locations": locations,
        "trajectories": dict(trajectories),
        "spatial_constraints": spatial_constraints,
        "layout": layout_data,
        "layout_mode": layout_mode,
        "quality_metrics": satisfaction,
        "terrain_url": terrain_url if not layer_id else None,
        "rivers": rivers,
        "roads": roads,
        "landmasses": landmass_result.get("landmasses", []),
        "shelves": landmass_result.get("shelves", []),
        "region_boundaries": region_boundaries,
        "portals": portals_response,
        "revealed_location_names": revealed_names,
        "spatial_scale": _effective_scale,
        "layer_spatial_scales": ws.layer_spatial_scales if ws else {},
        "canvas_size": {"width": _resp_cw, "height": _resp_ch},
        "geography_context": geo_context,
        "location_conflicts": location_conflicts,
        "max_mention_count": max((l["mention_count"] for l in locations), default=1),
        "suggested_min_mentions": 3 if len(locations) > 300 else (2 if len(locations) > 150 else 1),
        "space_theme": space_theme,
    }
    if geo_coords_raw:
        # Apply user lat/lng overrides on top of auto-resolved coordinates
        geo_overrides = await _load_geo_overrides(novel_id)
        for loc_name, (lat, lng) in geo_overrides.items():
            geo_coords_raw[loc_name] = {"lat": lat, "lng": lng}
        result["geo_coords"] = geo_coords_raw

    # Include world_structure summary and layer_layouts when no specific layer requested
    if not layer_id:
        result["world_structure"] = ws_summary
        result["layer_layouts"] = layer_layouts

    # Cache result
    _map_cache[cache_key] = (_time.time(), result)
    return result
