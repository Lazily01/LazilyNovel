"""The hierarchy consolidation pipeline (Steps 0-13)."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import Counter

from .geo_data import (
    _MOUNTAINS_TO_PROVINCE,
    _PREFECTURE_TO_PROVINCE,
    _PROVINCES,
    _PROVINCE_TIER,
    _RIVERS_TO_PROVINCE,
    _ROOT_TIER,
)
from .helpers import (
    _get_roots,
    _is_foreign_novel,
    _is_geographic_name,
    _is_sub_location_name,
    _parse_compound_name,
    _parse_location_suffix,
    _parse_variant_name,
    _safe_set_parent,
    _tiered_catchall,
)

logger = logging.getLogger(__name__)

def consolidate_hierarchy(
    location_parents: dict[str, str],
    location_tiers: dict[str, str],
    novel_genre_hint: str | None = None,
    parent_votes: dict[str, Counter] | None = None,
    saved_parents: dict[str, str] | None = None,
    synonym_pairs: list[tuple[str, str]] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Consolidate location hierarchy to reduce roots to single digits.

    Args:
        location_parents: Current child → parent mapping (modified in place and returned).
        location_tiers: Current location → tier mapping (modified in place and returned).
        novel_genre_hint: Genre of the novel (historical/wuxia/fantasy/etc.).
        parent_votes: Vote counters for diagnostics (optional, read-only).
        saved_parents: Previously saved parent mapping (optional). Used as fallback
            for orphan roots — prefer saved parent over 天下 to prevent regressions.
        synonym_pairs: List of (canonical, alias) pairs from macro skeleton.
            Alias locations are merged into canonical: children transferred, alias removed.

    Returns:
        Updated (location_parents, location_tiers) tuple.
    """
    genre = novel_genre_hint or "unknown"

    all_known = set(location_tiers.keys())
    changes_made = 0

    # 旧版本会给所有作品无条件造「天下 / 主世界」根。现实或无法识别题材的作品中，
    # 它们只是算法哨兵，不是小说里的真实地点。旧 VoteBuilder 还会把已保存父边
    # 回灌成“投票”，因此不能拿 votes 判断真伪；题材白名单才是可信边界。
    # 必须在整理前移除，否则后续 catch-all 会继续把全部地点挂回假根。
    if genre not in ("fantasy", "wuxia", "historical"):
        synthetic_roots = {"天下", "主世界", "世界"}
        unsupported = {
            name for name in synthetic_roots
            if name in all_known
        }
        if unsupported:
            for name in unsupported:
                location_tiers.pop(name, None)
                location_parents.pop(name, None)
            for child, parent in list(location_parents.items()):
                if parent in unsupported:
                    del location_parents[child]
            all_known.difference_update(unsupported)
            changes_made += len(unsupported)
            logger.info("Removed unsupported synthetic roots: %s", sorted(unsupported))

# ── Step 0: Break any pre-existing cycles ──
    # Cycles can persist from earlier versions or edge cases in _resolve_parents.
    # Walk each parent chain; if we revisit a node, break the weakest edge.
    checked: set[str] = set()
    cycles_broken = 0
    for start in list(location_parents):
        if start in checked:
            continue
        visited: list[str] = []
        visited_set: set[str] = set()
        node = start
        while node in location_parents and node not in visited_set:
            visited.append(node)
            visited_set.add(node)
            node = location_parents[node]
        checked.update(visited_set)
        if node in visited_set:
            # Found a cycle — collect edges in the cycle and remove the weakest
            cycle_edges: list[tuple[str, str, int]] = []
            cur = node
            while True:
                parent = location_parents[cur]
                vote_count = (
                    parent_votes.get(cur, Counter()).get(parent, 0)
                    if parent_votes
                    else 0
                )
                cycle_edges.append((cur, parent, vote_count))
                cur = parent
                if cur == node:
                    break
            weakest = min(cycle_edges, key=lambda e: e[2])
            del location_parents[weakest[0]]
            cycles_broken += 1
    if cycles_broken:
        logger.info("Broke %d pre-existing cycle(s) in location_parents", cycles_broken)

    # ── Step 0.5: Merge synonym locations ──
    # When the macro skeleton identifies two hub names as synonyms (e.g.,
    # 神京/都中), merge the alias into the canonical name: transfer all
    # children, update all parent references, remove alias from tiers.
    if synonym_pairs:
        # Realm/fantasy keywords — reject merges targeting dreamworlds
        _REALM_KW = frozenset("幻梦仙灵冥虚魔妖鬼")

        for canonical, alias in synonym_pairs:
            if canonical not in all_known or alias not in all_known:
                continue
            if canonical == alias:
                continue
            # Safety: reject if canonical is a realm/fantasy name
            if any(kw in canonical for kw in _REALM_KW):
                logger.info(
                    "Synonym merge rejected (realm name): %s ← %s", canonical, alias,
                )
                continue
            # Safety: if alias has many more children, swap direction
            # (the one with more children is the established hub)
            canon_children = sum(1 for p in location_parents.values() if p == canonical)
            alias_children = sum(1 for p in location_parents.values() if p == alias)
            if alias_children > canon_children * 3 and alias_children > 5:
                canonical, alias = alias, canonical
                # Re-check realm safety after swap
                if any(kw in canonical for kw in _REALM_KW):
                    logger.info(
                        "Synonym merge rejected after swap (realm name): %s ← %s",
                        canonical, alias,
                    )
                    continue
                logger.info(
                    "Synonym merge: swapped direction (children %d vs %d): %s ← %s",
                    alias_children, canon_children, canonical, alias,
                )
            # Transfer children: any node whose parent is alias → canonical
            for child, parent in list(location_parents.items()):
                if parent == alias:
                    location_parents[child] = canonical
            # If alias itself has a parent, remove that entry
            location_parents.pop(alias, None)
            # If canonical had alias as parent, remove it
            if location_parents.get(canonical) == alias:
                del location_parents[canonical]
            # Remove alias from tiers (keep canonical's tier)
            location_tiers.pop(alias, None)
            all_known.discard(alias)
            changes_made += 1
            logger.info("Synonym merge: %s → %s", alias, canonical)

# Snapshot input parents for oscillation damping at the end
    input_parents = dict(location_parents)

    # Import TIER_ORDER and _get_suffix_rank once
    from src.services.world_structure_agent import TIER_ORDER, _get_suffix_rank

    # ── Genre-specific: Chinese geography steps (Steps 1-2) ──
    # Province tier fixes and province inversion fixes only apply to
    # genres where Chinese geography is relevant.
    is_foreign = _is_foreign_novel(location_tiers)
    skip_chinese_geo = genre != "historical" or is_foreign

    if not skip_chinese_geo:
        # ── Step 1: Fix province tiers first ──
        for prov in _PROVINCES:
            if prov in location_tiers:
                location_tiers[prov] = _PROVINCE_TIER

    # ── Step 2: Fix inverted province relationships ──
    # (Only for Chinese-geography genres)
    if not skip_chinese_geo:
        for prov in list(_PROVINCES):
            if prov not in location_parents:
                continue
            current_parent = location_parents[prov]
            if current_parent not in _PROVINCES and current_parent != "天下":
                parent_tier = location_tiers.get(current_parent, "city")
                parent_rank = TIER_ORDER.get(parent_tier, 4)
                if parent_rank > TIER_ORDER.get(_PROVINCE_TIER, 1):
                    wrong_parent = current_parent
                    del location_parents[prov]
                    if wrong_parent not in location_parents:
                        _safe_set_parent(
                            wrong_parent, prov, location_parents,
                            f"province inversion fix: {prov} was child of {wrong_parent}",
                        )
                    changes_made += 1

    # ── Step 2b: Fix tier inversions in the full hierarchy (ALL genres) ──
    # Buildings parenting cities, rooms parenting regions — wrong in ANY genre.
    # Uses suffix rank (primary) and tier order (fallback) for direction detection.
    # Example: "大尉府" (building) → child "东京" (city) → reversed!
    #
    # IMPORTANT: Collect all fixes first, then apply in batch to avoid
    # race conditions where one fix undoes another during iteration.
    inversion_fixes: list[tuple[str, str]] = []  # (child, parent) pairs to reverse
    for child, parent in list(location_parents.items()):
        # Explicit compound names are stronger evidence than coarse tier labels:
        # 医院走廊 belongs to 医院 even when both were classified as building.
        if child.startswith(parent):
            continue
        if not skip_chinese_geo and (parent in _PROVINCES or parent == "天下"):
            continue

        should_fix = False

        # Conservative inversion detection: only compare like-with-like.
        # Suffix rank is unreliable across types (e.g., 府 = prefecture OR manor),
        # so mixing suffix rank with tier rank causes false inversions.
        child_suf = _get_suffix_rank(child)
        parent_suf = _get_suffix_rank(parent)
        if child_suf is not None and parent_suf is not None:
            # Both have suffix → high-confidence comparison
            if parent_suf > child_suf:
                should_fix = True
        elif child_suf is None and parent_suf is None:
            # Neither has suffix → use tier comparison
            child_rank = TIER_ORDER.get(location_tiers.get(child, "city"), 4)
            parent_rank = TIER_ORDER.get(location_tiers.get(parent, "city"), 4)
            if parent_rank > child_rank:
                should_fix = True
            elif parent_rank == child_rank and _is_sub_location_name(parent) and _is_geographic_name(child):
                should_fix = True
        # Mixed (one has suffix, one doesn't): skip — ambiguous, let
        # _resolve_parents's vote-based result stand.

        if should_fix:
            inversion_fixes.append((child, parent))

    # Apply fixes: for each inverted pair, free the child and optionally reverse
    inversions_fixed = 0
    for child, parent in inversion_fixes:
        # Verify the relationship still exists (may have been modified by earlier fix)
        if location_parents.get(child) != parent:
            continue
        del location_parents[child]
        # Only reverse (make old-parent a child of old-child) if old-parent
        # doesn't already have its own parent. Otherwise we'd OVERWRITE a
        # correct parent assignment (e.g., 大观园→荣国府 overwritten by
        # 大观园→甬道 when fixing 甬道→大观园 inversion).
        if parent not in location_parents:
            if _safe_set_parent(parent, child, location_parents,
                                f"tier-inversion: {parent} was parent of {child}"):
                inversions_fixed += 1
                changes_made += 1
            else:
                changes_made += 1
        else:
            changes_made += 1

    if inversions_fixed:
        logger.info("Fixed %d tier inversions", inversions_fixed)

    # ── Step 2b+: Same-tier sibling separation ──
    # When both child and parent have no recognizable suffix and the same
    # LLM-classified tier (e.g., both "kingdom" for 挪威→丹麦), they are
    # likely siblings, not parent-child. Remove the false relationship.
    # This is a safety net for foreign/transliterated names that bypass
    # suffix-based sibling detection in _resolve_parents().
    _SIBLING_TIERS = {"kingdom", "region", "continent", "city"}
    same_tier_fixed = 0
    for child, parent in list(location_parents.items()):
        child_suf = _get_suffix_rank(child)
        parent_suf = _get_suffix_rank(parent)
        if child_suf is not None or parent_suf is not None:
            continue  # has suffix → handled by suffix-based logic
        child_tier = location_tiers.get(child, "city")
        parent_tier = location_tiers.get(parent, "city")
        if child_tier != parent_tier:
            continue
        if child_tier not in _SIBLING_TIERS:
            continue
        # Same tier, no suffix, sibling-candidate tier → break relationship
        del location_parents[child]
        same_tier_fixed += 1
        changes_made += 1
        logger.debug(
            "Same-tier sibling separation: %s ↔ %s (both %s, no suffix)",
            child, parent, child_tier,
        )
    if same_tier_fixed:
        logger.info("Same-tier sibling separation: %d pairs", same_tier_fixed)

    # ── Step 2c: Rescue remaining noise roots ──
    # Some roots are clearly sub-locations (粪窖边, 后门, etc.) that shouldn't
    # be roots. If they have geographic children, reverse the relationship.
    roots = _get_roots(location_parents)
    for root in list(roots):
        if root == "天下" or root in _PROVINCES:
            continue
        if not _is_sub_location_name(root):
            continue

        # Find direct children of this root
        direct_children = [c for c, p in location_parents.items() if p == root]
        if not direct_children:
            continue

        # Find the best child to become the new parent
        # Prefer children with geographic names and higher tiers
        best_child = None
        best_rank = 999
        for c in direct_children:
            c_tier = location_tiers.get(c, "city")
            c_rank = TIER_ORDER.get(c_tier, 4)
            if _is_geographic_name(c) and c_rank < best_rank:
                best_child = c
                best_rank = c_rank
            elif best_child is None and c_rank < best_rank:
                best_child = c
                best_rank = c_rank

        if best_child is not None:
            # Move all children except best_child to be children of best_child
            for c in direct_children:
                if c == best_child:
                    continue
                location_parents[c] = best_child
            # Remove best_child→root and make root→best_child
            del location_parents[best_child]
            if _safe_set_parent(root, best_child, location_parents,
                                f"noise-root-rescue: {root} → child of {best_child}"):
                changes_made += 1
            else:
                # Just orphan the root — it's noise
                pass

    # ── Oscillation damping ──
    # Detect direction flips: if A→B in input became B→A after consolidation,
    # and suffix rank doesn't clearly justify the flip, revert it.
    # This prevents infinite oscillation for ambiguous pairs (e.g., 后宫↔宫廷).
    damped = 0
    for child, parent in list(location_parents.items()):
        # Check if this is a flip of an input relationship
        if input_parents.get(parent) == child:
            # Input had parent→child (parent was child of child)
            # Now we have child→parent — this is a direction flip
            child_suf = _get_suffix_rank(child)
            parent_suf = _get_suffix_rank(parent)
            if child.startswith(parent):
                continue
            # Only keep the flip if suffix rank clearly justifies it
            if child_suf is not None and parent_suf is not None and parent_suf < child_suf:
                continue  # Flip is justified: parent is bigger by suffix rank
            # Check tier as secondary signal
            child_tier = location_tiers.get(child, "city")
            parent_tier = location_tiers.get(parent, "city")
            child_rank = TIER_ORDER.get(child_tier, 4)
            parent_rank = TIER_ORDER.get(parent_tier, 4)
            if parent_rank < child_rank:
                continue  # Flip is justified: parent has clearly bigger tier
            # Not clearly justified — revert to input direction
            del location_parents[child]
            if _safe_set_parent(parent, child, location_parents, "oscillation-damp"):
                damped += 1
            else:
                # Can't revert (cycle) — just remove the relationship
                damped += 1
    if damped:
        logger.info("Oscillation damping: reverted %d ambiguous flips", damped)

    # ── Steps 3-11: Chinese geography-specific consolidation ──
    # Only applies to genres where Chinese geography is relevant.
    if skip_chinese_geo:
        if is_foreign or genre not in ("fantasy", "wuxia"):
            # Foreign novel: skip 天下 (Chinese concept), just run tiered catch-all
            # with no uber_root so orphans only get adopted via prefix matching.
            catchall_adopted = _tiered_catchall(
                all_known, None, location_parents, location_tiers,
            )
        else:
            # Fantasy/urban: use 天下 catch-all as before
            uber_root = "天下"
            if uber_root not in location_tiers:
                location_tiers[uber_root] = _ROOT_TIER
            catchall_adopted = _tiered_catchall(
                all_known, uber_root, location_parents, location_tiers,
            )
        changes_made += catchall_adopted

        # Last-line semantic guardrails after inversion/damping. Compound-name
        # containment is deterministic, while an interior room cannot be the
        # parent of an unrelated landmark.
        interior_suffixes = ("厕所", "走廊", "产房", "供血室", "食堂", "车间", "宿舍")
        for child, parent in list(location_parents.items()):
            if parent.endswith(interior_suffixes) and not child.startswith(parent):
                del location_parents[child]
        ordered_locations = sorted(all_known, key=len, reverse=True)
        for child in all_known:
            for candidate in ordered_locations:
                if candidate != child and len(candidate) >= 2 and child.startswith(candidate):
                    location_parents[child] = candidate
                    break

        final_roots = _get_roots(location_parents)
        logger.info(
            "Hierarchy consolidation (genre=%s, foreign=%s): %d generic fixes, "
            "%d final roots, skipped Chinese geo steps",
            genre, is_foreign, changes_made, len(final_roots),
        )
        return location_parents, location_tiers

    # ── Step 3: Parse compound names ──
    # "山东济州" → create 山东 > 山东济州 hierarchy
    for name in list(all_known):
        parsed = _parse_compound_name(name)
        if parsed is None:
            continue
        province, local_part = parsed

        # Ensure province exists in tiers
        if province not in location_tiers:
            location_tiers[province] = _PROVINCE_TIER
            all_known.add(province)

        # Connect compound name to province
        if name not in location_parents:
            if _safe_set_parent(name, province, location_parents, "compound"):
                changes_made += 1

        # If the local_part also exists standalone, connect it too
        if local_part in all_known and local_part not in location_parents:
            if _safe_set_parent(local_part, province, location_parents, "compound-local"):
                changes_made += 1

    # ── Step 4: Parse location suffixes ──
    # "东京城外" → parent = "东京", "济州城下" → parent = "济州"
    for name in list(all_known):
        if name in location_parents:
            continue
        parsed = _parse_location_suffix(name, all_known)
        if parsed is not None:
            base, _ = parsed
            if _safe_set_parent(name, base, location_parents, "suffix"):
                changes_made += 1

    # ── Step 4b: Parse variant names ──
    # "苏州城" → parent = "苏州", "孟州城" → parent = "孟州"
    for name in list(all_known):
        if name in location_parents:
            continue
        base = _parse_variant_name(name, all_known)
        if base is not None:
            if _safe_set_parent(name, base, location_parents, "variant"):
                changes_made += 1

    # ── Step 5: Bridge roots to provinces via geo table ──
    roots = _get_roots(location_parents)

    for root in list(roots):
        if root in _PROVINCES or root == "天下":
            continue

        # Try multiple lookup strategies
        province = None

        # 5a: Exact match in prefecture table
        province = _PREFECTURE_TO_PROVINCE.get(root)

        # 5b: Mountain/river tables
        if province is None:
            province = _MOUNTAINS_TO_PROVINCE.get(root)
        if province is None:
            province = _RIVERS_TO_PROVINCE.get(root)

        # 5c: Strip common suffixes for fuzzy match
        if province is None and len(root) >= 3:
            for suffix in ("府", "州", "县", "城"):
                if root.endswith(suffix):
                    base = root[:-1]
                    for alt_suffix in ("", "州", "府"):
                        alt = base + alt_suffix if alt_suffix else base
                        province = _PREFECTURE_TO_PROVINCE.get(alt)
                        if province:
                            break
                    if not province:
                        province = _MOUNTAINS_TO_PROVINCE.get(base)
                if province:
                    break

        # 5d: Try compound name parsing on the root
        if province is None:
            parsed = _parse_compound_name(root)
            if parsed:
                province = parsed[0]  # province prefix

        if province:
            if province not in location_tiers:
                location_tiers[province] = _PROVINCE_TIER
                all_known.add(province)
            if _safe_set_parent(root, province, location_parents, "geo-bridge"):
                changes_made += 1

    # ── Step 6: Connect provinces to uber-root ──
    #
    # uber-root 的语义是"现实地理的顶层容器"，**只在中国地理语境下才有意义**。
    #
    # ⚠️ 此前是 `uber_root = "天下"` **无条件**注入并写进 tiers —— 对现实题材
    # （《许三观卖血记》：县城 + 丝厂/医院/戏院）会凭空造出一个虚构的「天下」根，
    # 无票节点（丝厂/供血室/候船室…）全被挂上去。2026-09-12 实测：14 个地点挂
    # 「天下」，而 tiers 里除它之外**一个真实地点都没有**（这正是 tiers 恒空
    # 之外的第二重伤害——唯一被分层的节点是个虚构根）。
    #
    # 现在：① 优先复用 tiers 里已有的 world 级节点；② 仅当**确实存在需要挂靠的
    # 根**（province 或「国」结尾）时才创建约定名「天下」；③ 否则保持多根森林。
    # 下游所有 uber_root 用法均已 None-safe（`_safe_set_parent` 有空值防御）。
    uber_root: str | None = None
    for _loc, _tier in location_tiers.items():
        if _tier == _ROOT_TIER:
            uber_root = _loc
            break

    _needs_uber_root = any(
        r in _PROVINCES or r.endswith("国") for r in _get_roots(location_parents)
    )
    if uber_root is None and _needs_uber_root:
        uber_root = "天下"
        location_tiers[uber_root] = _ROOT_TIER
        all_known.add(uber_root)
        changes_made += 1

    roots = _get_roots(location_parents)
    provinces_connected = 0
    for root in list(roots):
        if uber_root is None or root == uber_root:
            continue
        if root in _PROVINCES:
            location_parents[root] = uber_root
            provinces_connected += 1
            changes_made += 1

    # ── Step 7: Connect foreign states and remaining 国-suffix to uber-root ──
    roots = _get_roots(location_parents)
    for root in list(roots):
        if uber_root is None or root == uber_root:
            continue
        if root.endswith("国"):
            location_parents[root] = uber_root
            if root not in location_tiers or location_tiers[root] not in ("world", "continent"):
                location_tiers[root] = "kingdom"
            changes_made += 1

    # ── Step 8: Prefix matching — connect roots starting with known prefectures ──
    # "青州地面" starts with "青州" → connect to 山东
    # "济州梁山泊边" starts with "济州" → connect to 山东
    # "扬州城外" starts with "扬州" → connect to 两浙
    roots = _get_roots(location_parents)
    # Build sorted lookup (longest match first to avoid partial matches)
    _all_geo_keys = sorted(
        list(_PREFECTURE_TO_PROVINCE.keys())
        + list(_MOUNTAINS_TO_PROVINCE.keys())
        + list(_RIVERS_TO_PROVINCE.keys()),
        key=len, reverse=True,
    )
    for root in list(roots):
        if root == uber_root or root in _PROVINCES:
            continue
        for geo_key in _all_geo_keys:
            if root.startswith(geo_key) and len(root) > len(geo_key):
                province = (
                    _PREFECTURE_TO_PROVINCE.get(geo_key)
                    or _MOUNTAINS_TO_PROVINCE.get(geo_key)
                    or _RIVERS_TO_PROVINCE.get(geo_key)
                )
                if province:
                    if province not in location_tiers:
                        location_tiers[province] = _PROVINCE_TIER
                    if _safe_set_parent(root, province, location_parents, f"prefix-match:{geo_key}"):
                        changes_made += 1
                        break

    # ── Step 9: Second pass — try to connect remaining roots ──
    roots = _get_roots(location_parents)
    for root in list(roots):
        if root == uber_root:
            continue

        # Try geo table again (some roots changed in previous steps)
        province = _PREFECTURE_TO_PROVINCE.get(root)
        if province is None:
            province = _MOUNTAINS_TO_PROVINCE.get(root)
        if province is None:
            province = _RIVERS_TO_PROVINCE.get(root)

        if province and province in location_parents:
            if _safe_set_parent(root, province, location_parents, "second-pass"):
                changes_made += 1
                continue

        # Try suffix parsing against all current locations (not just all_known)
        current_all = set(location_parents.keys()) | set(location_parents.values())
        parsed = _parse_location_suffix(root, current_all)
        if parsed is not None:
            base, _ = parsed
            if _safe_set_parent(root, base, location_parents, "second-pass-suffix"):
                changes_made += 1
                continue

        base = _parse_variant_name(root, current_all)
        if base is not None:
            if _safe_set_parent(root, base, location_parents, "second-pass-variant"):
                changes_made += 1

    # ── Step 9b: Ensure known geographic locations are under correct provinces ──
    # This is the MOST IMPORTANT fix: after all tier inversion fixes and geo bridging,
    # check that locations in _PREFECTURE_TO_PROVINCE / _MOUNTAINS / _RIVERS are
    # actually under their correct province. If not (e.g., 东京 is still under 大尉府),
    # reparent them.
    all_geo_lookups = {
        **_PREFECTURE_TO_PROVINCE,
        **_MOUNTAINS_TO_PROVINCE,
        **_RIVERS_TO_PROVINCE,
    }
    geo_rescues = 0
    for loc_name, expected_province in all_geo_lookups.items():
        if loc_name not in location_parents and loc_name not in all_known:
            continue  # Location doesn't exist in this novel
        if loc_name not in location_parents:
            # Location exists but has no parent — connect to province
            if expected_province not in location_tiers:
                location_tiers[expected_province] = _PROVINCE_TIER
            if _safe_set_parent(loc_name, expected_province, location_parents, "geo-rescue-orphan"):
                geo_rescues += 1
                changes_made += 1
            continue

        # Check if location is already correctly placed (under its province somewhere)
        current = loc_name
        visited = {current}
        is_under_correct = False
        while current in location_parents:
            current = location_parents[current]
            if current in visited:
                break
            visited.add(current)
            if current == expected_province:
                is_under_correct = True
                break

        if is_under_correct:
            continue  # Already correctly placed

        # Location is NOT under its expected province. Reparent it.
        # First, save current parent and children so we can reconnect them
        old_parent = location_parents[loc_name]

        # Ensure province exists
        if expected_province not in location_tiers:
            location_tiers[expected_province] = _PROVINCE_TIER
        if expected_province not in location_parents:
            # Province not yet connected to uber_root
            _safe_set_parent(expected_province, uber_root, location_parents, "geo-rescue-province")

        # Reparent: remove from old parent, connect to province
        del location_parents[loc_name]
        if _safe_set_parent(loc_name, expected_province, location_parents, f"geo-rescue:{loc_name}→{expected_province}"):
            geo_rescues += 1
            changes_made += 1
            # Reconnect old_parent and its remaining children to this location.
            # The old_parent was likely a sub-location of loc_name
            # (e.g., 大尉府 was in 东京, 梁中书府 was in 北京).
            if old_parent != uber_root and old_parent not in _PROVINCES:
                # Move old_parent's remaining children to loc_name
                old_parent_children = [c for c, p in location_parents.items() if p == old_parent]
                for orphan in old_parent_children:
                    if orphan != loc_name:
                        location_parents[orphan] = loc_name
                # Make old_parent a child of loc_name
                _safe_set_parent(old_parent, loc_name, location_parents, f"geo-rescue-adopt:{old_parent}→{loc_name}")
        else:
            # Can't reparent (cycle), restore old
            location_parents[loc_name] = old_parent

    if geo_rescues:
        logger.info("Geo-rescued %d locations to correct provinces", geo_rescues)


    # Helper: try saved parent before falling back to uber_root
    _REALM_KW = "幻梦仙灵冥虚魔"

    def _try_saved_or_uber(orphan: str, reason: str) -> bool:
        """Try to reconnect orphan to its saved parent; fall back to uber_root."""
        nonlocal changes_made
        if saved_parents and not any(kw in orphan for kw in _REALM_KW):
            old_p = saved_parents.get(orphan)
            if old_p and old_p != uber_root and old_p in all_known:
                # Check the saved parent itself is in the hierarchy
                # (either has a parent or IS the uber_root's child)
                if old_p in location_parents or any(
                    p == old_p for p in location_parents.values()
                ):
                    if _safe_set_parent(orphan, old_p, location_parents,
                                        f"saved-fallback:{reason}"):
                        changes_made += 1
                        return True
        if _safe_set_parent(orphan, uber_root, location_parents, reason):
            changes_made += 1
            return True
        return False

    # ── Step 10: Connect large-subtree roots first (before geographic roots) ──
    # Large subtree roots (e.g., 荣国府 with many children) establish anchor
    # points in the hierarchy. Running this BEFORE geographic root connection
    # ensures intermediate parents (like 都中) are available for saved_parents
    # fallback in subsequent steps.
    roots = _get_roots(location_parents)
    for root in list(roots):
        if root == uber_root or root in _PROVINCES:
            continue
        # Count descendants
        desc_count = 0
        queue = [root]
        while queue:
            node = queue.pop()
            for c, p in location_parents.items():
                if p == node:
                    desc_count += 1
                    queue.append(c)
                    if desc_count > 5:
                        break
            if desc_count > 5:
                break
        # Only connect roots with substantial subtrees
        if desc_count >= 5:
            _try_saved_or_uber(root, "large-subtree-to-root")

    # ── Step 11: Connect remaining geographic roots to uber-root ──
    # Any root with a proper geographic name that couldn't be mapped to a
    # province gets connected directly to 天下 rather than being an orphan root.
    # Runs AFTER large-subtree step so saved_parents fallback can find
    # intermediate parents (e.g., 都中) established in the previous step.
    roots = _get_roots(location_parents)
    for root in list(roots):
        if root == uber_root:
            continue
        if _is_geographic_name(root) and not _is_sub_location_name(root):
            _try_saved_or_uber(root, "geo-to-root")

    # ── Step 11.5: Kingdom/Region→Continent rescue (v0.63.0) ──
    # When continent-tier locations exist, kingdom and region-tier orphans should
    # attach to the nearest continent, NOT uber_root.
    # Prevents kingdoms (车迟国) AND regions (黄风岭, 花果山) from sitting under 天下.
    continents = [loc for loc, t in location_tiers.items()
                  if t == "continent" and loc != uber_root]
    if continents and uber_root:
        kingdom_orphans = [
            loc for loc in all_known
            if loc not in location_parents
            and loc != uber_root
            and location_tiers.get(loc) in ("kingdom", "region")
        ]
        kingdom_rescued = 0
        for orphan in kingdom_orphans:
            # Strategy 1: Check parent_votes for continent evidence
            # Prefer continent candidates even if not top-voted, since continent
            # is the correct tier for kingdom/region orphans.
            best_continent = None
            best_votes = 0
            if parent_votes and orphan in parent_votes:
                for candidate, votes in parent_votes[orphan].items():
                    if candidate in continents and votes > best_votes:
                        best_continent = candidate
                        best_votes = votes
                # Also check: does the orphan's top-voted parent belong to a continent?
                # E.g., 花果山's top vote might be 傲来国, which belongs to 东胜神洲.
                if not best_continent:
                    top_parent = parent_votes[orphan].most_common(1)
                    if top_parent:
                        top_name = top_parent[0][0]
                        top_continent = location_parents.get(top_name)
                        if top_continent in continents:
                            best_continent = top_continent
            # Strategy 2: Check saved_parents
            if not best_continent and saved_parents:
                saved_p = saved_parents.get(orphan)
                if saved_p in continents:
                    best_continent = saved_p
            # Strategy 3: Pick the continent with most kingdom children (dominant)
            if not best_continent and len(continents) == 1:
                best_continent = continents[0]
            elif not best_continent:
                # Pick continent with highest kingdom child count
                continent_scores = {}
                for c in continents:
                    child_count = sum(
                        1 for ch, p in location_parents.items()
                        if p == c and location_tiers.get(ch) == "kingdom"
                    )
                    continent_scores[c] = child_count
                if continent_scores:
                    best_continent = max(continent_scores, key=continent_scores.get)

            if best_continent:
                if _safe_set_parent(orphan, best_continent, location_parents,
                                    f"kingdom-rescue:{orphan}→{best_continent}"):
                    kingdom_rescued += 1
                    changes_made += 1

        if kingdom_rescued:
            logger.info(
                "Kingdom→Continent rescue: %d kingdoms assigned to continents "
                "(continents: %s)", kingdom_rescued, continents,
            )

    # ── Step 12: Tiered catch-all — adopt orphan nodes with intermediate matching ──
    catchall_adopted = _tiered_catchall(
        all_known, uber_root, location_parents, location_tiers,
        saved_parents=saved_parents,
    )
    changes_made += catchall_adopted

    # ── Step 13 (v0.71.1): Phantom cleanup ──
    # 移除证据弱 + 无必要性的幻影节点:
    # - 不在 parent_votes 里(无章节提及)
    # - 不是任何节点的父(没有后代)
    # - 不是 uber_root / 主世界
    # 这类节点是历史骨架残留或 rebuild 中间产物,会膨胀 world_structure.
    if parent_votes:
        _UBER_ROOT_NAMES = {"天下", "主世界", "世界", uber_root}
        parent_set = {p for p in location_parents.values() if p}
        mentioned = set(parent_votes.keys())
        # Also count nodes mentioned as parents (they got parent votes from children)
        for child_votes in parent_votes.values():
            mentioned.update(child_votes.keys())

        phantom_candidates = [
            n for n in list(location_tiers.keys())
            if n not in _UBER_ROOT_NAMES
            and n not in mentioned
            and n not in parent_set       # no children → not a required scaffold
            and n not in location_parents  # no parent edge either
        ]
        phantoms_removed = 0
        for n in phantom_candidates:
            location_tiers.pop(n, None)
            phantoms_removed += 1
        if phantoms_removed:
            logger.info(
                "Phantom cleanup: removed %d zero-evidence leaf nodes", phantoms_removed
            )
            changes_made += phantoms_removed

    # ── Final stats ──
    final_roots = _get_roots(location_parents)
    logger.info(
        "Hierarchy consolidation: %d changes, %d provinces connected, "
        "%d final roots (of %d before)",
        changes_made, provinces_connected, len(final_roots), 148,
    )
    if len(final_roots) <= 20:
        logger.info("Final roots: %s", sorted(final_roots))

    return location_parents, location_tiers
