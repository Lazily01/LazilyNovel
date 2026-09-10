"""父节点投票重建(由原 world_structure_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class ParentVotesMixin:
    async def _rebuild_parent_votes(self) -> dict[str, Counter]:
        """Rebuild parent votes from existing parents (baseline) + chapter facts.

        Existing location_parents are injected as baseline votes (weight=2 each)
        so that accumulated knowledge from the original analysis is preserved.
        Chapter fact votes add on top. When chapter_facts are sparse (e.g., analysis
        was interrupted), the baseline prevents all parents from being wiped out.

        Side effect: populates ``self._location_frequencies`` with per-location
        mention counts across all chapters (used for frequency-based tiering).
        Also populates ``self._chapter_primary_settings`` mapping chapter_id → primary
        setting location name (used for micro-location auto-mount).
        """
        from sqlalchemy import select

        from shared.models.analyzer import AnalyzerChapterFact
        from src.db.database import async_session

        votes: dict[str, Counter] = {}

        # Uber-root exemption: names like "天下" are generic but valid as hierarchy root
        uber_root_name = self._find_uber_root(
            self.structure.location_parents if self.structure else {}
        )

        async with async_session() as session:
            cursor = await session.execute(
                select(AnalyzerChapterFact.fact_json)
                .where(AnalyzerChapterFact.novel_id == self.novel_id)
                .order_by(AnalyzerChapterFact.chapter_id)
            )
            rows = cursor.fetchall()

        # Pre-scan: build (child, parent) pairs from chapter facts for targeted
        # baseline filtering. Only skip baseline entries that CONTRADICT chapter
        # fact evidence — keep entries that AGREE or have no CF info at all.
        _cf_parent_pairs: set[tuple[str, str]] = set()
        _children_with_cf_evidence: set[str] = set()
        for row in rows:
            data = row[0]  # JSONB 直接是对象
            for loc in data.get("locations", []):
                name = loc.get("name", "")
                parent = loc.get("parent", "")
                if name and parent and parent != "None" and name != parent:
                    _cf_parent_pairs.add((name, parent))
                    _children_with_cf_evidence.add(name)
            for sr in data.get("spatial_relationships", []):
                if sr.get("relation_type") == "contains":
                    source = sr.get("source", "")
                    target = sr.get("target", "")
                    if source and target:
                        _cf_parent_pairs.add((target, source))
                        _children_with_cf_evidence.add(target)

        # Inject existing parents as baseline votes (weight=1).
        # Skip entries where: (a) parent is phantom (not in tiers), OR
        # (b) the child has chapter fact evidence but this specific child→parent
        # pair is NOT supported by any chapter fact — likely a stale artifact
        # from previous buggy consolidation (e.g., 维扬→太虚幻境).
        if self.structure and self.structure.location_parents:
            known_locs = set(self.structure.location_tiers.keys())
            baseline_injected = 0
            baseline_skipped = 0
            for child, parent in self.structure.location_parents.items():
                if parent not in known_locs and parent != uber_root_name:
                    baseline_skipped += 1
                    continue  # phantom parent
                if child in _children_with_cf_evidence and \
                   (child, parent) not in _cf_parent_pairs:
                    baseline_skipped += 1
                    continue  # contradicts chapter fact evidence
                votes.setdefault(child, Counter())[parent] += 1
                baseline_injected += 1
            if baseline_skipped:
                logger.info(
                    "Baseline injection: %d injected, %d skipped (phantom/contradicted)",
                    baseline_injected, baseline_skipped,
                )

        tiers = self.structure.location_tiers if self.structure else {}
        all_known = set(tiers.keys())

        # ── v0.67.1: Build location frequency map (mention counts) ──
        # Used by _resolve_parents for frequency-based tiering: core(≥10),
        # regular(3-9), micro(≤2). Micro-locations skip expensive global vote
        # resolution and auto-mount to their chapter's primary setting.
        loc_freq: Counter = Counter()
        chapter_settings: dict[int, str] = {}  # chapter_id → primary setting
        loc_chapters: dict[str, list[int]] = {}  # location → [chapter_ids]
        for row in rows:
            data = row[0]  # JSONB 直接是对象（Row 不支持字符串下标）
            ch_id = data.get("chapter_id", 0)
            locations = data.get("locations", [])
            for loc in locations:
                name = loc.get("name", "")
                if name:
                    loc_freq[name] += 1
                    loc_chapters.setdefault(name, []).append(ch_id)
            # Determine primary setting for this chapter (highest-tier setting)
            setting_candidates = [
                loc for loc in locations
                if loc.get("role") == "setting" and loc.get("name")
                and (not _is_generic_location(loc["name"]) or loc["name"] == uber_root_name)
            ]
            if setting_candidates:
                best_rank = 999
                best_name = ""
                for loc in setting_candidates:
                    suf = _get_suffix_rank(loc["name"])
                    rank = suf if suf is not None else TIER_ORDER.get(
                        tiers.get(loc["name"], "city"), 4)
                    if rank < best_rank:
                        best_rank = rank
                        best_name = loc["name"]
                if best_name:
                    chapter_settings[ch_id] = best_name
            elif locations:
                for loc in locations:
                    ln = loc.get("name", "")
                    if ln and (not _is_generic_location(ln) or ln == uber_root_name):
                        chapter_settings[ch_id] = ln
                        break
        self._location_frequencies = loc_freq
        self._chapter_primary_settings = chapter_settings
        self._location_chapters = loc_chapters
        _n_core = sum(1 for c in loc_freq.values() if c >= 10)
        _n_regular = sum(1 for c in loc_freq.values() if 3 <= c <= 9)
        _n_micro = sum(1 for c in loc_freq.values() if c <= 2)
        logger.info(
            "Location frequency map: %d total (%d core≥10, %d regular 3-9, %d micro≤2)",
            len(loc_freq), _n_core, _n_regular, _n_micro,
        )

        # Rebuild peer pairs from chapter facts
        self._peer_pairs.clear()
        for row in rows:
            data = row[0]  # JSONB 直接是对象（Row 不支持字符串下标）
            for loc in data.get("locations", []):
                peers = loc.get("peers")
                name = loc.get("name", "")
                if peers and name:
                    for peer_name in peers:
                        if peer_name and peer_name != name:
                            self._peer_pairs.add(frozenset({name, peer_name}))
        if self._peer_pairs:
            logger.info("Rebuilt %d peer pairs from chapter facts", len(self._peer_pairs))

        # Collect spatial neighbor pairs for post-loop propagation (A.1)
        spatial_neighbors: list[tuple[str, str]] = []
        # Collect character-location co-occurrence per chapter (A.3)
        char_chapter_locs: dict[str, dict[int, set[str]]] = {}

        total_chapters = max(len(rows), 1)

        for chapter_idx, row in enumerate(rows):
            data = row[0]  # JSONB 直接是对象（Row 不支持字符串下标）
            # Temporal weight: later chapters get slightly higher weight (1.0 ~ 1.5)
            # to address "geographic drift" in long novels (Story 2.2)
            chapter_weight = 1.0 + 0.5 * (chapter_idx / total_chapters)
            # A.3: Collect character locations per chapter
            chapter_id = data.get("chapter_id", 0)
            for char in data.get("characters", []):
                char_name = char.get("name", "")
                locs_in_ch = char.get("locations_in_chapter", [])
                if char_name and locs_in_ch:
                    if char_name not in char_chapter_locs:
                        char_chapter_locs[char_name] = {}
                    if chapter_id not in char_chapter_locs[char_name]:
                        char_chapter_locs[char_name][chapter_id] = set()
                    for loc in locs_in_ch:
                        if loc and (not _is_generic_location(loc) or loc == uber_root_name):
                            char_chapter_locs[char_name][chapter_id].add(loc)

            for loc in data.get("locations", []):
                parent = loc.get("parent")
                name = loc.get("name", "")
                if parent and name and name != parent:
                    if (not _is_generic_location(name) or name == uber_root_name) and \
                       (not _is_generic_location(parent) or parent == uber_root_name):
                        # Peer vote suppression: weight ÷ 3 when child-parent are known peers
                        pair_key = frozenset({name, parent})
                        if pair_key in self._peer_pairs:
                            votes.setdefault(name, Counter())[parent] += 0.33 * chapter_weight
                        else:
                            votes.setdefault(name, Counter())[parent] += 1 * chapter_weight
            for sr in data.get("spatial_relationships", []):
                rel_type = sr.get("relation_type", "")
                source = sr.get("source", "")
                target = sr.get("target", "")
                if not source or not target or source == target:
                    continue
                if (_is_generic_location(source) and source != uber_root_name) or \
                   (_is_generic_location(target) and target != uber_root_name):
                    continue

                # Collect adjacent/direction/in_between pairs for propagation
                if rel_type in ("adjacent", "direction", "in_between"):
                    spatial_neighbors.append((source, target))
                    continue

                if rel_type != "contains":
                    continue
                # Defensive weight reduction for contains relationships
                weight = {"high": 2, "medium": 1, "low": 1}.get(sr.get("confidence", "low"), 1)
                # Direction validation: unified effective rank (suffix > tier)
                source_suf = _get_suffix_rank(source)
                target_suf = _get_suffix_rank(target)
                src_rank_eff = source_suf if source_suf is not None else TIER_ORDER.get(
                    tiers.get(source, "city"), 4)
                tgt_rank_eff = target_suf if target_suf is not None else TIER_ORDER.get(
                    tiers.get(target, "city"), 4)
                if src_rank_eff > tgt_rank_eff:
                    source, target = target, source
                elif src_rank_eff == tgt_rank_eff:
                    if source.startswith(target) and len(source) > len(target):
                        source, target = target, source
                    elif not (target.startswith(source) and len(target) > len(source)):
                            weight = 1
                votes.setdefault(target, Counter())[source] += weight * chapter_weight

            # ── Chapter primary setting → parent inference (rebuild) ──
            locations = data.get("locations", [])
            setting_candidates = [
                loc for loc in locations
                if loc.get("role") == "setting" and (
                    not _is_generic_location(loc.get("name", ""))
                    or loc.get("name", "") == uber_root_name
                )
            ]
            primary_setting = None
            if setting_candidates:
                best_rank = 999
                for loc in setting_candidates:
                    loc_name = loc.get("name", "")
                    suf = _get_suffix_rank(loc_name)
                    rank = suf if suf is not None else TIER_ORDER.get(
                        tiers.get(loc_name, "city"), 4)
                    if rank < best_rank:
                        best_rank = rank
                        primary_setting = loc_name
            elif locations:
                for loc in locations:
                    loc_name = loc.get("name", "")
                    if loc_name and (
                        not _is_generic_location(loc_name)
                        or loc_name == uber_root_name
                    ):
                        primary_setting = loc_name
                        break

            # Skip realm/fantasy primary settings to prevent dream chapters
            # from polluting real-world hierarchy (e.g., 太虚幻境 chapter
            # assigning parent votes to 荣国府 interior locations).
            if primary_setting and not _is_realm_location(primary_setting):
                _p_suf = _get_suffix_rank(primary_setting)
                p_rank = _p_suf if _p_suf is not None else TIER_ORDER.get(
                    tiers.get(primary_setting, "city"), 4)
                for loc in locations:
                    loc_name = loc.get("name", "")
                    if loc_name == primary_setting or loc.get("parent"):
                        continue
                    if not loc_name or (
                        _is_generic_location(loc_name) and loc_name != uber_root_name
                    ):
                        continue
                    if loc.get("role") in ("referenced", "boundary"):
                        continue
                    _c_suf = _get_suffix_rank(loc_name)
                    c_rank = _c_suf if _c_suf is not None else TIER_ORDER.get(
                        tiers.get(loc_name, "city"), 4)
                    if c_rank <= p_rank:
                        continue  # same or larger tier → sibling, not child
                    votes.setdefault(loc_name, Counter())[primary_setting] += 2

        # ── Spatial neighbor propagation (adjacent/direction/in_between) ──
        # If A is adjacent/near B and B has a confident parent C, propagate A→C.
        # Up to 2 rounds to allow transitive propagation (A→B→C chain).
        if spatial_neighbors:
            total_propagated = 0
            for _round in range(2):
                propagated = 0
                for a, b in spatial_neighbors:
                    for from_loc, to_loc in [(a, b), (b, a)]:
                        from_votes = votes.get(from_loc)
                        if not from_votes:
                            continue
                        best_parent, best_count = from_votes.most_common(1)[0]
                        if best_parent and best_parent != to_loc and best_count >= 2:
                            existing = votes.get(to_loc, Counter()).get(best_parent, 0)
                            if existing == 0:
                                votes.setdefault(to_loc, Counter())[best_parent] += 1
                                propagated += 1
                total_propagated += propagated
                if propagated == 0:
                    break
            if total_propagated:
                logger.info(
                    "Spatial neighbor propagation: %d pairs, %d votes propagated",
                    len(spatial_neighbors), total_propagated,
                )

        # ── Character colocation → parent inference (A.3) ──
        if char_chapter_locs:
            self._infer_parents_from_character_colocation(
                char_chapter_locs, votes, tiers,
            )

        # ── Uber-root vote capping ──
        # Uber-root parent votes (e.g., parent=天下) are allowed through the
        # generic filter so locations like 维扬 don't become orphans. But for
        # locations with specific parents (like 荣国府→都中), uber-root's many
        # chapter mentions would drown out specific signals. Cap uber-root votes
        # to 2 when OTHER parent candidates exist.
        if uber_root_name:
            capped = 0
            for loc_name, counter in votes.items():
                if uber_root_name in counter and len(counter) > 1:
                    # Has both uber-root and specific parents — cap uber-root
                    if counter[uber_root_name] > 2:
                        counter[uber_root_name] = 2
                        capped += 1
            if capped:
                logger.info(
                    "Uber-root vote capping: capped %d locations' %s votes to 2",
                    capped, uber_root_name,
                )

        return votes
