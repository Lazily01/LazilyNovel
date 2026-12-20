"""Parsing, cycle-safety and tier-matching helpers for hierarchy consolidation."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from .geo_data import (
    _LOCATION_SUFFIXES,
    _PREFECTURE_TO_PROVINCE,
    _PROVINCE_PREFIXES,
    _PROVINCES,
    _VARIANT_SUFFIXES,
)

logger = logging.getLogger(__name__)


def _parse_compound_name(name: str) -> tuple[str, str] | None:
    """Try to split a compound location name into (province, local_name).

    Examples:
        "山东济州" → ("山东", "济州")
        "江西信州" → ("江西", "信州")
        "山东济州郓城县" → ("山东", "济州郓城县")

    Returns None if not a compound name.
    """
    for prefix in sorted(_PROVINCE_PREFIXES, key=len, reverse=True):
        if name.startswith(prefix) and len(name) > len(prefix):
            suffix = name[len(prefix):]
            # Avoid splitting names where the suffix is just a direction/suffix word
            if suffix in ("路上", "一带", "方面", "地方"):
                continue
            return (prefix, suffix)
    return None


def _parse_location_suffix(name: str, known_locations: set[str]) -> tuple[str, str] | None:
    """Try to split a location name into (base_location, suffix).

    Only succeeds if the base_location is a known location name.

    Examples:
        "东京城外" → ("东京", "城外") if "东京" is known
        "济州城下" → ("济州", "城下") if "济州" is known

    Returns None if no match.
    """
    for suffix in sorted(_LOCATION_SUFFIXES, key=len, reverse=True):
        if name.endswith(suffix) and len(name) > len(suffix):
            base = name[:-len(suffix)]
            if base in known_locations:
                return (base, suffix)
    return None


def _parse_variant_name(name: str, known_locations: set[str]) -> str | None:
    """Check if a name is a variant of a known location (e.g., 苏州城 → 苏州).

    Returns the base location name if it's a variant, None otherwise.
    """
    for suffix in _VARIANT_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            base = name[:-len(suffix)]
            if base in known_locations:
                return base
    return None


def _would_create_cycle(
    child: str, parent: str, location_parents: dict[str, str],
) -> bool:
    """Check if adding child→parent would create a cycle."""
    if child == parent:
        return True
    # Walk up from parent to see if we reach child
    visited: set[str] = {child}
    node = parent
    while node in location_parents:
        if node in visited:
            return True
        visited.add(node)
        node = location_parents[node]
    return node in visited


def _safe_set_parent(
    child: str,
    parent: str,
    location_parents: dict[str, str],
    reason: str = "",
) -> bool:
    """Set parent with cycle prevention. Returns True if successful."""
    # 全局防御：child/parent 任一为空直接拒绝。
    # 必要性：uber_root 在"没有真实世界级节点可用"时可能是 None
    # （见 consolidate.py Step 6 —— 现实题材不应凭空造「天下」）。
    # 若不拦，下一行会把 location_parents[child] = None 写成坏数据。
    if not child or not parent:
        return False
    if child == parent:
        return False
    if _would_create_cycle(child, parent, location_parents):
        logger.debug(
            "Cycle prevented: %s → %s (%s)", child, parent, reason,
        )
        return False
    location_parents[child] = parent
    return True


def _get_roots(location_parents: dict[str, str]) -> set[str]:
    """Get all root nodes (parents that are not themselves children)."""
    children = set(location_parents.keys())
    parents = set(location_parents.values())
    return parents - children


# ── Sub-location name patterns ──
# Names ending with these suffixes are highly likely to be sub-locations
# and should never be root nodes parenting proper geographic locations.
_SUB_LOCATION_ENDINGS: tuple[str, ...] = (
    # Positional suffixes — "X门外", "X门内", "X前", "X后"
    "门外", "门内", "门前", "门后", "门头",
    "前", "后面", "旁边", "上面", "下面",
    # Interior/exterior
    "里", "里面", "内", "外", "外面",
    "中", "中间",
    # Building parts
    "上", "下", "边", "头",
    # Compound building/room patterns
    "房内", "房里", "房中", "房前", "房后",
    "厅上", "厅内", "厅里", "厅中",
    "堂内", "堂里", "堂中", "堂上",
    "阁儿里", "阁儿内", "阁内",
    "墙下", "墙外", "墙边",
    "树下", "树林",
)

# Names containing these patterns are very likely sub-locations
_SUB_LOCATION_PATTERNS: tuple[str, ...] = (
    "粪窖", "打麦场", "葡萄架", "化人场", "牢城营",
)


def _is_sub_location_name(name: str) -> bool:
    """Check if a location name looks like a sub-location based on name patterns.

    Sub-locations are building parts, relative positions, interior rooms, etc.
    that should never be roots of a geographic hierarchy.
    """
    # Very short names are often sub-locations
    if len(name) <= 2 and name not in _PROVINCES:
        return True

    # Check ending patterns
    for suffix in sorted(_SUB_LOCATION_ENDINGS, key=len, reverse=True):
        if name.endswith(suffix) and len(name) > len(suffix):
            # Single-char suffixes: require name length >= 3 to avoid
            # false positives on valid 2-char place names (都中, 河上)
            if len(suffix) == 1 and len(name) <= 2:
                continue
            return True

    # Check containing patterns
    for pat in _SUB_LOCATION_PATTERNS:
        if pat in name:
            return True

    return False


def _is_geographic_name(name: str) -> bool:
    """Check if a location name looks like a proper geographic entity.

    Proper geographic names typically end with administrative or natural
    geographic suffixes (州, 府, 县, 山, 岭, 江, etc.).
    """
    _GEO_SUFFIXES = (
        "州", "府", "县", "郡", "路", "京",
        "城", "镇", "村", "庄", "寨", "营", "驿", "关", "隘",
        "山", "岭", "峰", "岗", "冈",
        "江", "河", "湖", "海", "泊", "溪", "港",
        "寺", "庙", "观", "庵", "祠",
        "国",
    )
    for suffix in _GEO_SUFFIXES:
        if name.endswith(suffix) and len(name) >= 2:
            return True
    return False


def _tiered_catchall(
    all_known: set[str],
    uber_root: str | None,
    location_parents: dict[str, str],
    location_tiers: dict[str, str],
    saved_parents: dict[str, str] | None = None,
) -> int:
    """Adopt orphan nodes with tiered intermediate matching before uber_root fallback.

    For building/site orphans, tries to find an existing node whose name is
    a prefix of the orphan name (e.g., "七玄门百药园" → "七玄门"). Falls back
    to uber_root if no suitable intermediate node is found.

    When uber_root is None (foreign novels), only prefix matching is performed
    and no fallback adoption occurs — orphans without a prefix match stay as roots.

    Returns the number of nodes adopted.
    """
    from src.services.world_structure_agent import TIER_ORDER

    # 1. Collect orphan nodes (skip uber_root, existing parents, worlds with >3 desc)
    orphans: list[str] = []
    for node in list(all_known):
        if node == uber_root or node in location_parents:
            continue
        node_tier = location_tiers.get(node, "city")
        if node_tier == "world":
            desc_count = 0
            queue = [c for c, p in location_parents.items() if p == node]
            seen: set[str] = set()
            while queue and desc_count <= 3:
                n = queue.pop()
                if n in seen:
                    continue
                seen.add(n)
                desc_count += 1
                queue.extend(c for c, p in location_parents.items() if p == n)
            if desc_count > 3:
                continue
        orphans.append(node)

    if not orphans:
        return 0

    # 2. Build candidate lookup: all nodes that already have a place in the hierarchy
    existing_nodes = set(location_parents.keys()) | set(location_parents.values())
    existing_nodes.discard(uber_root)
    # Sort by name length descending for longest-prefix-first matching
    sorted_candidates = sorted(existing_nodes, key=len, reverse=True)

    # 3. Sort orphans: most specific (building/room) first, so they can find
    #    intermediate parents before less specific orphans are processed
    orphans.sort(
        key=lambda n: TIER_ORDER.get(location_tiers.get(n, "city"), 4),
        reverse=True,
    )

    adopted = 0
    tiered_matches = 0

    for orphan in orphans:
        orphan_tier = location_tiers.get(orphan, "city")
        orphan_rank = TIER_ORDER.get(orphan_tier, 4)

        matched = False

        # Try name prefix matching: orphan starts with a known node's name
        # e.g., "七玄门百药园" starts with "七玄门"
        if orphan_rank >= 4:  # city or more specific
            for candidate in sorted_candidates:
                if candidate == orphan:
                    continue
                if not orphan.startswith(candidate) or len(candidate) < 2:
                    continue
                cand_tier = location_tiers.get(candidate, "city")
                cand_rank = TIER_ORDER.get(cand_tier, 4)
                if cand_rank < orphan_rank:  # candidate is a bigger entity
                    if _safe_set_parent(orphan, candidate, location_parents,
                                        f"tiered-catchall:{orphan}→{candidate}"):
                        matched = True
                        tiered_matches += 1
                        adopted += 1
                        break

        # D.4: Try dominant intermediate node matching for site/building orphans
        # Search up to 3 levels deep to find the best adoption target
        if not matched and orphan_rank >= 5 and uber_root is not None:
            dominant = None
            dominant_desc = 0
            # BFS: check uber_root children, then their children, etc. (max 3 levels)
            search_parents = [uber_root]
            for _depth in range(3):
                next_parents = []
                for sp in search_parents:
                    sp_children = [c for c, p in location_parents.items() if p == sp]
                    for uc in sp_children:
                        uc_rank = TIER_ORDER.get(location_tiers.get(uc, "city"), 4)
                        if uc_rank >= orphan_rank or uc_rank < 2:
                            continue
                        # Skip realm/fantasy locations (幻/梦/仙/灵/冥/虚/魔)
                        # — they should not adopt real-world orphans
                        if any(kw in uc for kw in "幻梦仙灵冥虚魔"):
                            continue
                        desc = sum(1 for c, p in location_parents.items() if p == uc)
                        if desc > 50:  # sanity cap: skip bloated nodes
                            continue
                        if desc > dominant_desc:
                            dominant = uc
                            dominant_desc = desc
                        if desc > 0:
                            next_parents.append(uc)
                search_parents = next_parents
                if not search_parents:
                    break
            if dominant and dominant_desc >= 2:
                if _safe_set_parent(orphan, dominant, location_parents,
                                    f"tiered-dominant:{orphan}→{dominant}"):
                    matched = True
                    tiered_matches += 1
                    adopted += 1

        # D.5: Try saved parent first, then uber_root (tier-gated)
        if not matched and uber_root is not None:
            # Prefer saved parent over uber_root to avoid regressions
            saved_ok = False
            _realm_kw = "幻梦仙灵冥虚魔"
            if saved_parents and not any(kw in orphan for kw in _realm_kw):
                old_p = saved_parents.get(orphan)
                if old_p and old_p != uber_root and old_p in all_known:
                    if old_p in location_parents or any(
                        p == old_p for p in location_parents.values()
                    ):
                        if _safe_set_parent(orphan, old_p, location_parents,
                                            f"catchall-saved:{orphan}→{old_p}"):
                            adopted += 1
                            saved_ok = True
            if not saved_ok and orphan_rank <= 4:  # city 及以上才直接挂天下
                if _safe_set_parent(orphan, uber_root, location_parents,
                                    f"catchall-adopt:{orphan}"):
                    adopted += 1
            # site/building 孤儿留为独立根（优于污染天下子节点）

    if adopted:
        logger.info(
            "Tiered catch-all: %d adopted (%d via intermediate matching, %d to %s)",
            adopted, tiered_matches, adopted - tiered_matches, uber_root,
        )
    return adopted


def _is_foreign_novel(location_tiers: dict[str, str]) -> bool:
    """Detect if locations suggest a foreign (non-Chinese) novel.

    Heuristic: if ≥3 location names match known foreign place patterns
    (entries in _SUPPLEMENT_GEO — US states, countries, world cities, etc.)
    and 0 locations match _PREFECTURE_TO_PROVINCE (Chinese historical geography),
    the novel is likely foreign (e.g., a translated Western novel).
    """
    from src.services.geo_resolver import _SUPPLEMENT_GEO

    location_names = set(location_tiers.keys())
    foreign_count = sum(1 for n in location_names if n in _SUPPLEMENT_GEO)
    chinese_count = sum(1 for n in location_names if n in _PREFECTURE_TO_PROVINCE)

    is_foreign = foreign_count >= 3 and chinese_count == 0
    if is_foreign:
        logger.info(
            "_is_foreign_novel: detected foreign novel "
            "(foreign_matches=%d, chinese_matches=%d)",
            foreign_count, chinese_count,
        )
    return is_foreign


