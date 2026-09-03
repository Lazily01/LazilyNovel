"""父节点解析/传递性修复/别名归一(由原 world_structure_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class ParentResolutionMixin:
    @staticmethod
    def _find_uber_root(location_parents: dict[str, str]) -> str | None:
        """Find the uber-root: the most-referenced root node in location_parents.

        The uber-root (e.g., "天下") is defined as the parent value that:
        1. Is NOT itself a child of anything (i.e., a true root)
        2. Has the most children pointing to it

        Returns the name, or None if no parents exist.
        """
        if not location_parents:
            return None
        children = set(location_parents.keys())
        parent_counts: Counter = Counter()
        for parent in location_parents.values():
            if parent not in children:
                parent_counts[parent] += 1
        if not parent_counts:
            return None
        return parent_counts.most_common(1)[0][0]

    def _resolve_parents(self) -> dict[str, str]:
        """Resolve authoritative parents from accumulated votes.

        Algorithm:
        1. For each child, pick the parent with the most votes.
        2. Apply name containment heuristic (fix reversed pairs).
        3. Apply direction validation: suffix rank (primary) > tier order (fallback).
           Suffix rank uses Chinese location name morphology (国>城>谷>洞>殿 etc.)
           and is more reliable than LLM-classified tiers.
        4. Skip entries overridden by user.
        5. Detect and break cycles (remove weakest link).
        """
        assert self.structure is not None

        # ── Uber-root vote capping (live analysis path) ──
        # Same logic as in _rebuild_parent_votes: cap uber-root votes to 2 when
        # other parent candidates exist, so specific parents like 都中 win over 天下.
        uber_root_name = self._find_uber_root(
            self.structure.location_parents) if self.structure.location_parents else None
        if uber_root_name:
            for _loc, counter in self._parent_votes.items():
                if uber_root_name in counter and len(counter) > 1:
                    if counter[uber_root_name] > 2:
                        counter[uber_root_name] = 2

        # Build known-locations set: tiers (classified) + vote keys (extracted as locations).
        # Vote keys are children that the LLM extracted as locations needing parents,
        # so they are definitely locations.  This filters out character names (e.g. 五色蛛)
        # that only appear as vote *values* (potential parents) but were never extracted
        # as a location themselves.
        known_locs: set[str] = set()
        if self.structure.location_tiers:
            known_locs.update(self.structure.location_tiers.keys())
        known_locs.update(self._parent_votes.keys())

        from src.services.hierarchy_consolidator import _is_sub_location_name

        # ── v0.67.1: Frequency-based tiering ──
        # Split locations into core(≥10), regular(3-9), micro(≤2).
        # Core + regular go through full vote resolution.
        # Micro-locations auto-mount to their chapter's primary setting via
        # simple vote winner — they skip expensive heuristics (intermediate
        # layer protection, sibling detection, etc.) that only matter for
        # structurally important locations.
        # Only active when frequency data is available (rebuild path).
        # During live analysis, _location_frequencies is empty → all locations
        # go through full resolution (freq=0 check disabled).
        loc_freq = self._location_frequencies
        _MICRO_FREQ_THRESHOLD = 2  # locations with freq≤2 are micro
        _freq_tiering_active = bool(loc_freq)  # only in rebuild path

        raw: dict[str, str] = {}
        micro_mounted: dict[str, str] = {}  # micro-locations auto-mounted
        pruned_micro: list[str] = []
        for child, votes in self._parent_votes.items():
            if not votes:
                continue
            freq = loc_freq.get(child, 0)

            # Micro-location handling: freq≤2 locations use simplified resolution
            if _freq_tiering_active and freq <= _MICRO_FREQ_THRESHOLD:
                # Still prune sub-locations with very few votes
                total_votes = sum(votes.values())
                if total_votes < _MIN_MICRO_VOTES and _is_sub_location_name(child):
                    pruned_micro.append(child)
                    continue
                # Auto-mount: pick vote winner, but avoid uber_root.
                # When the only/best vote is uber_root (LLM didn't know the parent),
                # fall back to the chapter's primary setting where this location
                # first appears — much more likely to be the correct parent.
                best_parent = None
                for winner, _count in votes.most_common():
                    if winner and winner != child:
                        if not known_locs or winner in known_locs:
                            if winner != uber_root_name:
                                best_parent = winner
                                break
                            elif best_parent is None:
                                best_parent = winner  # fallback to root
                if best_parent == uber_root_name and self._location_chapters:
                    # Use chapter primary setting as better parent
                    ch_ids = self._location_chapters.get(child, [])
                    for ch_id in ch_ids:
                        setting = self._chapter_primary_settings.get(ch_id)
                        if (setting and setting != child
                                and setting != uber_root_name
                                and (not known_locs or setting in known_locs)):
                            best_parent = setting
                            break
                if best_parent:
                    micro_mounted[child] = best_parent
                continue

            # Core + regular: full vote resolution
            for winner, _count in votes.most_common():
                if winner and winner != child:
                    if not known_locs or winner in known_locs:
                        raw[child] = winner
                        break

        if pruned_micro:
            logger.info(
                "Micro-location pruning: removed %d locations from hierarchy (%s...)",
                len(pruned_micro), ", ".join(pruned_micro[:5]),
            )
        if micro_mounted:
            logger.info(
                "Micro-location auto-mount: %d locations (freq≤%d) use simplified parent",
                len(micro_mounted), _MICRO_FREQ_THRESHOLD,
            )

        # ── v0.67: Intermediate layer protection ──
        # When a child skips 2+ tiers to its parent (e.g., 花果山→东胜神洲),
        # check if there's a closer intermediate parent in the votes.
        # This prevents the flat hierarchy where everything hangs off the root.
        intermediate_fixes = 0
        for child in list(raw):
            parent = raw.get(child)
            if not parent:
                continue
            child_rank = _get_suffix_rank(child)
            parent_rank = _get_suffix_rank(parent)
            # Only check when both have recognizable suffixes and gap >= 2
            if child_rank is None or parent_rank is None:
                continue
            rank_gap = child_rank - parent_rank
            if rank_gap < 2:
                continue  # direct parent or 1 tier gap — OK
            # Look for intermediate candidates in this child's votes
            for candidate, cand_votes in self._parent_votes.get(child, Counter()).items():
                if candidate == parent or candidate == child:
                    continue
                cand_rank = _get_suffix_rank(candidate)
                if cand_rank is None:
                    continue
                # Candidate must be between child and parent in rank
                if parent_rank < cand_rank < child_rank and cand_votes >= 1:
                    # Verify the candidate itself has the current parent as ancestor
                    cand_parent = raw.get(candidate)
                    if cand_parent == parent or (
                        candidate in self._parent_votes
                        and parent in self._parent_votes.get(candidate, Counter())
                    ):
                        raw[child] = candidate
                        intermediate_fixes += 1
                        logger.debug(
                            "Intermediate fix: %s → %s (was %s, gap=%d)",
                            child, candidate, parent, rank_gap,
                        )
                        break

        if intermediate_fixes:
            logger.info(
                "Intermediate layer protection: %d fixes applied",
                intermediate_fixes,
            )

        # ── Name containment heuristic ──
        raw = self._apply_name_containment_heuristic(raw)

        # ── Peer-aware sibling detection ──
        # When A→B exists and {A, B} is a known peer pair (from extraction),
        # treat as siblings directly — find common parent for both.
        peer_promoted = 0
        for child in list(raw):
            parent = raw.get(child)
            if not parent:
                continue
            pair = frozenset({child, parent})
            if pair in self._peer_pairs:
                common = _find_common_parent(
                    child, parent, self._parent_votes, known_locs,
                )
                if common and common != child and common != parent:
                    raw[child] = common
                    raw[parent] = common
                    peer_promoted += 1
                    logger.debug(
                        "Peer sibling: %s ↔ %s → parent %s (peer evidence)",
                        child, parent, common,
                    )
        if peer_promoted:
            logger.info("Peer-aware sibling promotion: %d pairs", peer_promoted)

        # ── Bidirectional conflict resolution ──
        # When both A→B and B→A exist in raw (both claim the other as parent),
        # resolve deterministically to prevent oscillation across rebuilds.
        resolved_bidir: set[tuple[str, str]] = set()
        for child in list(raw):
            parent = raw.get(child)
            if parent and parent in raw and raw[parent] == child:
                pair = tuple(sorted([child, parent]))
                if pair in resolved_bidir:
                    continue
                resolved_bidir.add(pair)
                a, b = pair  # a < b alphabetically
                a_suf = _get_suffix_rank(a)
                b_suf = _get_suffix_rank(b)

                # ── Sibling detection ──
                # When suffix ranks are equal (or both unknown) and vote counts
                # are close (ratio < 2:1), treat as siblings and search for a
                # common third-party parent instead of forcing a direction.
                if a_suf == b_suf:
                    a_to_b = self._parent_votes.get(a, Counter()).get(b, 0)
                    b_to_a = self._parent_votes.get(b, Counter()).get(a, 0)
                    ratio = (
                        max(a_to_b, b_to_a) / max(min(a_to_b, b_to_a), 1)
                    )
                    if ratio < 2.0:
                        common = _find_common_parent(
                            a, b, self._parent_votes, known_locs,
                        )
                        if common:
                            raw.pop(a, None)
                            raw.pop(b, None)
                            raw[a] = common
                            raw[b] = common
                            logger.debug(
                                "Sibling cluster: %s ↔ %s → parent %s "
                                "(suf=%s/%s, votes=%d/%d)",
                                a, b, common, a_suf, b_suf, a_to_b, b_to_a,
                            )
                            continue

                # Use suffix rank to determine correct direction
                if a_suf is not None and b_suf is not None and a_suf != b_suf:
                    if a_suf < b_suf:
                        # a is bigger → a is parent → keep raw[b]=a, remove raw[a]
                        raw.pop(a, None)
                    else:
                        raw.pop(b, None)
                else:
                    # Same rank or unknown: deterministic alphabetical tiebreak.
                    # The name sorting later alphabetically is child.
                    raw.pop(a, None)  # keep raw[b]=a (b is child of a)
                logger.debug(
                    "Bidirectional resolved: %s ↔ %s (suf=%s/%s)",
                    a, b, a_suf, b_suf,
                )

        # ── Direction validation: suffix rank (primary) > tier order (fallback) ──
        # Suffix rank is derived from Chinese location name morphology (e.g.,
        # 国=kingdom, 城=city, 谷=region) and is more reliable than LLM-classified
        # tiers, which are often chaotic (e.g., a valley classified as "continent").
        validated: dict[str, str] = {}
        for child, parent in raw.items():
            child_suf = _get_suffix_rank(child)
            parent_suf = _get_suffix_rank(parent)

            should_flip = False

            # Unified effective rank: prefer suffix rank, fall back to tier
            child_rank_eff = child_suf if child_suf is not None else TIER_ORDER.get(
                self.structure.location_tiers.get(child, "city"), 4)
            parent_rank_eff = parent_suf if parent_suf is not None else TIER_ORDER.get(
                self.structure.location_tiers.get(parent, "city"), 4)
            if parent_rank_eff > child_rank_eff:
                should_flip = True

            if should_flip:
                if parent not in validated:
                    validated[parent] = child
                    logger.debug(
                        "Direction fix: %s ⊂ %s → reversed (suffix=%s/%s)",
                        child, parent, child_suf, parent_suf,
                    )
                else:
                    # parent already has a parent assignment — keep original direction
                    validated[child] = parent
            else:
                validated[child] = parent

        # ── Same-tier sibling promotion ──
        # When child has the same scale as its parent (e.g., both "府" or
        # both kingdom-tier foreign names), they are likely siblings, not
        # parent-child. Search for a common third-party parent and reassign.
        # This catches single-direction cases (e.g., 宁国府→荣国府, 挪威→丹麦)
        # that the bidirectional conflict resolution above does not trigger for.
        _SIBLING_CANDIDATE_SUFFIXES = {"府", "城", "寨", "庄", "镇", "村", "国", "州"}
        # Tiers where same-tier locations are very likely siblings (not nested)
        _SIBLING_CANDIDATE_TIERS = {"kingdom", "region", "continent", "city"}
        sibling_promoted = 0
        for child in list(validated):
            parent = validated.get(child)
            if not parent:
                continue
            child_suf = _get_suffix_rank(child)
            parent_suf = _get_suffix_rank(parent)

            is_sibling_candidate = False
            sibling_label = ""

            if child_suf is not None and parent_suf is not None:
                # Both have suffix → require same rank and notable suffix
                if child_suf != parent_suf:
                    continue
                child_suffix_char = None
                for suffix, _tier in _NAME_SUFFIX_TIER:
                    if child.endswith(suffix):
                        child_suffix_char = suffix
                        break
                if child_suffix_char not in _SIBLING_CANDIDATE_SUFFIXES:
                    continue
                is_sibling_candidate = True
                sibling_label = f"suffix={child_suffix_char}"
            elif child_suf is None and parent_suf is None:
                # Both unknown suffix (e.g., transliterated foreign names)
                # → check if same LLM-classified tier
                child_tier = self.structure.location_tiers.get(child, "city")
                parent_tier = self.structure.location_tiers.get(parent, "city")
                if child_tier != parent_tier:
                    continue
                if child_tier not in _SIBLING_CANDIDATE_TIERS:
                    continue
                is_sibling_candidate = True
                sibling_label = f"tier={child_tier}"
            else:
                continue  # mixed → skip

            if not is_sibling_candidate:
                continue

            # Search for common parent
            common = _find_common_parent(
                child, parent, self._parent_votes, known_locs,
            )
            if common and common != child and common != parent:
                validated[child] = common
                validated[parent] = common
                sibling_promoted += 1
                logger.debug(
                    "Same-tier sibling: %s ↔ %s → parent %s (%s)",
                    child, parent, common, sibling_label,
                )
            elif is_sibling_candidate and child_suf is None:
                # No common parent found for foreign names — just remove the
                # wrong parent-child relationship (orphan is better than wrong)
                del validated[child]
                sibling_promoted += 1
                logger.debug(
                    "Same-tier sibling orphaned: %s ↔ %s (no common parent, %s)",
                    child, parent, sibling_label,
                )
        if sibling_promoted:
            logger.info("Same-tier sibling promotion: %d pairs", sibling_promoted)

        # Skip user-overridden entries
        result: dict[str, str] = {}
        for child, parent in validated.items():
            if ("location_parent", child) not in self._overridden_keys:
                result[child] = parent

        # Cycle detection: for each node, walk the parent chain.
        # If we revisit a node, there's a cycle — break at the weakest link.
        for start in list(result):
            visited: set[str] = set()
            node = start
            while node in result and node not in visited:
                visited.add(node)
                node = result[node]
            if node in visited:
                # Found a cycle — find the weakest edge in the cycle
                cycle_edges: list[tuple[str, str, int]] = []
                cur = node
                while True:
                    parent = result[cur]
                    count = self._parent_votes.get(cur, Counter()).get(parent, 0)
                    cycle_edges.append((cur, parent, count))
                    cur = parent
                    if cur == node:
                        break
                # Remove the edge with the lowest vote count
                weakest = min(cycle_edges, key=lambda e: e[2])
                del result[weakest[0]]

        # ── v0.67.1: Merge micro-mounted locations back ──
        # Micro-locations use simplified parent resolution (vote winner only),
        # skipping all heuristics above. Merge them into the result now.
        # If micro-location's parent was reassigned by heuristics, follow the chain.
        micro_merge_count = 0
        for child, parent in micro_mounted.items():
            if ("location_parent", child) in self._overridden_keys:
                continue
            # Follow parent chain: if parent was itself reassigned, use the new parent
            effective_parent = result.get(parent, parent)
            result[child] = effective_parent
            micro_merge_count += 1
        if micro_merge_count:
            logger.info(
                "Micro-location merge: %d locations added to hierarchy",
                micro_merge_count,
            )

        # ── Collect suspicious pairs for LLM reflection ──
        # Only check core+regular locations (micro-locations are auto-mounted)
        location_tiers = self.structure.location_tiers if self.structure else {}
        suspicious: list[dict] = []
        for child, parent in result.items():
            if _freq_tiering_active and loc_freq.get(child, 0) <= _MICRO_FREQ_THRESHOLD:
                continue  # skip micro-locations
            if not parent:
                continue
            reasons = []
            # Rule 1: Same suffix rank
            c_rank = _get_suffix_rank(child)
            p_rank = _get_suffix_rank(parent)
            if c_rank is not None and p_rank is not None and c_rank == p_rank:
                reasons.append("same_suffix")
            # Rule 2: Close vote counts (ratio < 2.0)
            child_votes = self._parent_votes.get(child, Counter())
            parent_as_vote = child_votes.get(parent, 0)
            runner_up = max((v for k, v in child_votes.items() if k != parent), default=0)
            if parent_as_vote > 0 and runner_up > 0 and parent_as_vote / runner_up < 2.0:
                reasons.append("close_votes")
            # Rule 3: Name containment (parent name inside child name)
            if len(parent) >= 2 and parent in child and parent != child:
                reasons.append("name_contained")
            if reasons:
                suspicious.append({
                    "child": child, "parent": parent,
                    "reasons": reasons,
                    "child_tier": location_tiers.get(child, "unknown"),
                    "parent_tier": location_tiers.get(parent, "unknown"),
                })
        self._suspicious_pairs = suspicious[:20]  # Cap at 20
        if suspicious:
            logger.info(
                "Suspicious pairs for reflection: %d (capped to %d)",
                len(suspicious), len(self._suspicious_pairs),
            )

        return result

    @staticmethod
    def _check_transitivity(
        parents: dict[str, str],
    ) -> list[tuple[str, str]]:
        """Check transitivity: walk each parent chain and verify suffix ranks decrease.

        Detects violations where an ancestor has a HIGHER suffix rank (= smaller
        geographic entity) than a descendant further down the chain.
        E.g., A(洲=1)→B(城=4)→C(国=2): rank(B)=4 > rank(C)=2 is a violation.

        Returns list of (ancestor, descendant) violation pairs.
        Complexity: O(V+E) — each node visited at most once via memoized chain walk.
        """
        violations: list[tuple[str, str]] = []
        # Cache: node → list of (node, rank) along its chain to root
        chain_cache: dict[str, list[tuple[str, int | None]]] = {}

        def _get_chain(node: str) -> list[tuple[str, int | None]]:
            if node in chain_cache:
                return chain_cache[node]
            chain: list[tuple[str, int | None]] = []
            visited: set[str] = set()
            cur = node
            while cur and cur not in visited:
                visited.add(cur)
                rank = _get_suffix_rank(cur)
                chain.append((cur, rank))
                cur = parents.get(cur)  # type: ignore[assignment]
                # If we hit a cached node, extend from cache
                if cur and cur in chain_cache:
                    chain.extend(chain_cache[cur])
                    break
            # Cache for all nodes in this chain
            for i, (n, _r) in enumerate(chain):
                chain_cache[n] = chain[i:]
            return chain

        for node in parents:
            chain = _get_chain(node)
            # Walk chain from child (index 0) toward root (last index)
            # Ranks should be non-decreasing toward child (child rank >= parent rank)
            # i.e., as we go UP the chain (toward root), ranks should decrease or stay
            for i in range(len(chain) - 1):
                child_name, child_rank = chain[i]
                ancestor_name, ancestor_rank = chain[i + 1]
                if (
                    child_rank is not None
                    and ancestor_rank is not None
                    and ancestor_rank > child_rank
                ):
                    violations.append((ancestor_name, child_name))

        return violations

    @staticmethod
    def fix_transitivity_violations(
        parents: dict[str, str],
        violations: list[tuple[str, str]],
    ) -> int:
        """Fix transitivity violations by removing the offending edge.

        For each (ancestor, descendant) violation, remove the edge where
        the ancestor (incorrectly smaller) is the child in the parents dict.
        Returns the number of edges removed.
        """
        removed = 0
        for ancestor, _descendant in violations:
            if ancestor in parents:
                del parents[ancestor]
                removed += 1
        return removed

    @staticmethod
    def normalize_location_aliases(
        votes: dict[str, Counter],
    ) -> dict[str, str]:
        """Merge suffix variant location names before vote resolution.

        Detects pairs where A is a substring of B and B = A + known suffix
        (from _NAME_SUFFIX_TIER). Merges A's votes into B.

        Returns merge map {short_name: canonical_long_name} for logging.
        """
        all_names = set(votes.keys())
        # Also collect names that appear as vote targets
        for counter in votes.values():
            all_names.update(counter.keys())

        suffix_chars = {s for s, _t in _NAME_SUFFIX_TIER if len(s) == 1}
        suffix_multi = {s for s, _t in _NAME_SUFFIX_TIER if len(s) >= 2}

        merge_map: dict[str, str] = {}
        sorted_names = sorted(all_names, key=len)

        for short in sorted_names:
            if len(short) < 2 or short in merge_map:
                continue
            for long in sorted_names:
                if long == short or not long.startswith(short) or len(long) <= len(short):
                    continue
                suffix_part = long[len(short):]
                if suffix_part in suffix_chars or suffix_part in suffix_multi:
                    merge_map[short] = long
                    break

        if not merge_map:
            return merge_map

        # Apply merges: transfer votes from short_name to long_name
        for short, canonical in merge_map.items():
            if short in votes:
                # Merge short's parent votes into canonical
                votes.setdefault(canonical, Counter()).update(votes.pop(short))
            # Also rename vote targets: if someone voted for short, redirect to canonical
            for child_counter in votes.values():
                if short in child_counter:
                    child_counter[canonical] = child_counter.get(canonical, 0) + child_counter.pop(short)

        if merge_map:
            logger.info(
                "Location alias normalization: merged %d variants (%s)",
                len(merge_map),
                ", ".join(f"{k}→{v}" for k, v in list(merge_map.items())[:5]),
            )

        return merge_map

    @staticmethod
    def _apply_name_containment_heuristic(raw: dict[str, str]) -> dict[str, str]:
        """Fix reversed parent relationships based on name containment.

        If child_name starts with parent_name (e.g., "黄原汽车站" startswith "黄原"),
        the relationship is correct (child ⊂ parent).
        If parent_name starts with child_name (e.g., "黄原" is child of "黄原汽车站"),
        the relationship is reversed and needs to be flipped.
        """
        result: dict[str, str] = {}
        for child, parent in raw.items():
            if len(child) > len(parent) and child.startswith(parent):
                # "黄原汽车站" startswith "黄原" → child⊂parent is correct
                result[child] = parent
            elif len(parent) > len(child) and parent.startswith(child):
                # "黄原" is marked as child of "黄原汽车站" → reversed!
                result[parent] = child
            else:
                result[child] = parent
        return result
