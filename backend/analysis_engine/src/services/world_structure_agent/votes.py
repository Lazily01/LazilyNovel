"""外部投票注入与共现父节点推断(由原 world_structure_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class VotesMixin:
    def inject_external_votes(self, votes: dict[str, Counter]) -> None:
        """Merge externally-produced parent votes into the internal accumulator.

        Used by post-analysis steps (SceneTransitionAnalyzer,
        LocationHierarchyReviewer) to inject additional signals without
        duplicating the resolution logic.
        """
        for child, counter in votes.items():
            if child not in self._parent_votes:
                self._parent_votes[child] = Counter()
            self._parent_votes[child] += counter
        if votes:
            logger.info(
                "Injected external votes: %d children affected",
                len(votes),
            )

    def propagate_sibling_parents(self, sibling_groups: list[list[str]]) -> None:
        """Propagate parent votes within sibling groups identified by SceneTransitionAnalyzer.

        If sibling group {A, B, C} and B has parent=X in votes, give A→X and C→X
        votes (weight=2). Only propagates when the parent is not a group member
        itself (to avoid circular references).
        """
        propagated = 0
        for group in sibling_groups:
            if len(group) < 2:
                continue
            group_set = set(group)
            # Collect all parent candidates from group members' votes
            group_parents: Counter = Counter()
            for member in group:
                member_votes = self._parent_votes.get(member)
                if not member_votes:
                    continue
                for parent, count in member_votes.items():
                    if parent not in group_set:
                        group_parents[parent] += count

            if not group_parents:
                continue

            # Propagate top parent to all members that lack a vote for it
            best_parent = group_parents.most_common(1)[0][0]
            for member in group:
                if member == best_parent:
                    continue
                existing = self._parent_votes.get(member, Counter()).get(best_parent, 0)
                if existing == 0:
                    self._parent_votes.setdefault(member, Counter())[best_parent] += 2
                    propagated += 1

        if propagated:
            logger.info(
                "Sibling parent propagation: %d groups, %d votes propagated",
                len(sibling_groups), propagated,
            )

    def _infer_parents_from_character_colocation(
        self,
        char_chapter_locs: dict[str, dict[int, set[str]]],
        votes: dict[str, Counter],
        tiers: dict[str, str],
    ) -> None:
        """Infer parent relationships from character-location co-occurrence.

        If a character visits both a large location (kingdom/region/city) and
        small locations (site/building) across ≥3 chapters, the small locations
        are likely inside the large one. Produces weak parent votes.

        Args:
            char_chapter_locs: {character: {chapter_id: set[location]}}
            votes: Accumulated parent votes (mutated in place).
            tiers: Location tier classifications.
        """
        inferred = 0

        for _char_name, chapter_locs in char_chapter_locs.items():
            # Count co-occurrence: how many chapters does (big, small) appear together?
            pair_counts: Counter = Counter()
            for _chapter_id, locs in chapter_locs.items():
                big_locs: list[tuple[str, int]] = []
                small_locs: list[tuple[str, int]] = []
                for loc in locs:
                    tier = tiers.get(loc, "city")
                    rank = TIER_ORDER.get(tier, 4)
                    # v0.63.0 S2a-3: Only region(3) and city(4) qualify as "big" parents.
                    # Exclude continent(1) and kingdom(2) — too coarse for co-occurrence
                    # inference. In novels like Journey to the West, protagonists visit
                    # dozens of kingdoms, causing spurious votes (龙宫→车迟国).
                    if rank in (3, 4):  # region or city only
                        big_locs.append((loc, rank))
                    elif rank >= 5:  # site or smaller (site=5, building=6)
                        small_locs.append((loc, rank))

                for big_loc, big_rank in big_locs:
                    for small_loc, small_rank in small_locs:
                        if small_rank - big_rank >= 1:  # relaxed from >=2 since big is now only region/city
                            pair_counts[(big_loc, small_loc)] += 1

            # Add votes for pairs with ≥5 co-occurrences (v0.63.0: 3→5 to reduce noise)
            for (big_loc, small_loc), count in pair_counts.items():
                if count >= 5:
                    # S2a-1: Skip if big and small are in different continents
                    # Walk parent chain to find continent for each
                    _existing_parents = self.structure.location_parents if self.structure else {}
                    big_cont = _find_continent(big_loc, _existing_parents, tiers)
                    small_cont = _find_continent(small_loc, _existing_parents, tiers)
                    if big_cont and small_cont and big_cont != small_cont:
                        continue  # Different continents → skip inference
                    weight = min(count, 3)
                    votes.setdefault(small_loc, Counter())[big_loc] += weight
                    inferred += 1

        if inferred:
            logger.info(
                "Character colocation inference: %d parent votes added",
                inferred,
            )
