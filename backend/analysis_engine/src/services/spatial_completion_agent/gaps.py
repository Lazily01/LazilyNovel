"""空间关系缺口检测(B1/B2/B3)(由原 spatial_completion_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class GapDetectionMixin:
    def _detect_gaps(
        self,
        facts: list[ChapterFact],
        loc_context: dict,
        existing: dict,
        ws,
    ) -> list[dict]:
        """Three-stage gap detection: trajectory → hierarchy → co-occurrence."""
        gaps: list[dict] = []
        seen_pairs: set[tuple[str, str]] = set()
        existing_pairs: set[tuple[str, str]] = set()
        for key in existing:
            existing_pairs.add((key[0], key[1]))
            existing_pairs.add((key[1], key[0]))

        tiers = loc_context["tiers"]
        parents = loc_context["parents"]
        loc_chapters = loc_context["loc_chapters"]
        loc_cooccurrence = loc_context["loc_cooccurrence"]
        trajectories = loc_context["trajectories"]

        # ── B1: Trajectory gaps ──
        for _person, path in trajectories.items():
            for i in range(len(path) - 1):
                a, b = path[i]["location"], path[i + 1]["location"]
                if a == b:
                    continue
                pair = tuple(sorted([a, b]))
                if pair in seen_pairs or pair in existing_pairs:
                    continue
                # Tier gap check
                tier_a = _TIER_RANK.get(tiers.get(a, "city"), 4)
                tier_b = _TIER_RANK.get(tiers.get(b, "city"), 4)
                if abs(tier_a - tier_b) > 1:
                    continue
                seen_pairs.add(pair)
                # Compute priority
                co = loc_cooccurrence.get(pair, 0) + loc_cooccurrence.get((pair[1], pair[0]), 0)
                mention = len(loc_chapters.get(a, set())) + len(loc_chapters.get(b, set()))
                priority = co * mention
                gaps.append({
                    "source": pair[0], "target": pair[1],
                    "gap_type": "trajectory",
                    "priority": priority,
                    "evidence_chapters": sorted(
                        loc_chapters.get(a, set()) & loc_chapters.get(b, set())
                    )[:5],
                })

        # ── B2: Hierarchy neighbor gaps (siblings + parent-child) ──
        children_of: dict[str, list[str]] = defaultdict(list)
        for child, parent in parents.items():
            children_of[parent].append(child)

        for parent, children in children_of.items():
            for i in range(len(children)):
                for j in range(i + 1, len(children)):
                    a, b = children[i], children[j]
                    pair = tuple(sorted([a, b]))
                    if pair in seen_pairs or pair in existing_pairs:
                        continue
                    # Co-occurrence threshold
                    co = loc_cooccurrence.get(pair, 0) + loc_cooccurrence.get((pair[1], pair[0]), 0)
                    if co < 2:
                        continue
                    seen_pairs.add(pair)
                    mention = len(loc_chapters.get(a, set())) + len(loc_chapters.get(b, set()))
                    gaps.append({
                        "source": pair[0], "target": pair[1],
                        "gap_type": "hierarchy",
                        "priority": co * mention,
                        "evidence_chapters": sorted(
                            loc_chapters.get(a, set()) & loc_chapters.get(b, set())
                        )[:5],
                    })

        # ── B3: High-frequency co-occurrence catch-all ──
        top_pairs = loc_cooccurrence.most_common(200)
        for (a, b), co in top_pairs:
            if co < 2:
                break
            pair = tuple(sorted([a, b]))
            if pair in seen_pairs or pair in existing_pairs:
                continue
            # Tier gap check
            tier_a = _TIER_RANK.get(tiers.get(a, "city"), 4)
            tier_b = _TIER_RANK.get(tiers.get(b, "city"), 4)
            if abs(tier_a - tier_b) > 2:
                continue
            seen_pairs.add(pair)
            mention = len(loc_chapters.get(a, set())) + len(loc_chapters.get(b, set()))
            gaps.append({
                "source": pair[0], "target": pair[1],
                "gap_type": "cooccurrence",
                "priority": co * mention,
                "evidence_chapters": sorted(
                    loc_chapters.get(a, set()) & loc_chapters.get(b, set())
                )[:5],
            })

        # Sort by priority descending, cap total to avoid excessive LLM calls
        gaps.sort(key=lambda g: g["priority"], reverse=True)
        max_gaps = MAX_LLM_BATCHES * PAIRS_PER_BATCH
        return gaps[:max_gaps]
