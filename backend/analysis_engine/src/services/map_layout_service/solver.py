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
from .constants import ADJACENT_DIST, CANVAS_MAX_X, CANVAS_MAX_Y, CANVAS_MIN_X, CANVAS_MIN_Y, CLUSTER_DIST, DIRECTION_MARGIN, MIN_SPACING, PARENT_RADIUS, PARENT_RADIUS_BY_TIER, SEPARATION_DIST, _CONF_RANK, _DIRECTION_VECTORS
from .constraints import _DEFAULT_MAX_SOLVER_LOCATIONS, _detect_and_remove_conflicts, _is_celestial, _is_non_geographic, _is_underworld, parse_distance

class ConstraintSolver:
    """Compute (x, y) layout for locations using spatial constraints."""

    def __init__(
        self,
        locations: list[dict],
        constraints: list[dict],
        user_overrides: dict[str, tuple[float, float]] | None = None,
        first_chapter: dict[str, int] | None = None,
        location_region_bounds: dict[str, tuple[float, float, float, float]] | None = None,
        canvas_bounds: tuple[float, float, float, float] | None = None,
        fixed_positions: dict[str, tuple[float, float]] | None = None,
    ):
        self.all_locations = locations
        self.constraints = _detect_and_remove_conflicts(constraints)
        # Merge fixed_positions into user_overrides (fixed from previous batch)
        self.user_overrides = dict(user_overrides or {})
        if fixed_positions:
            self.user_overrides.update(fixed_positions)
        self.first_chapter = first_chapter or {}
        # Per-location region bounds: name -> (x1, y1, x2, y2)
        self._location_region_bounds = location_region_bounds or {}
        # Custom canvas bounds: (x_min, y_min, x_max, y_max)
        if canvas_bounds is not None:
            self._canvas_min_x = canvas_bounds[0]
            self._canvas_min_y = canvas_bounds[1]
            self._canvas_max_x = canvas_bounds[2]
            self._canvas_max_y = canvas_bounds[3]
        else:
            self._canvas_min_x = CANVAS_MIN_X
            self._canvas_min_y = CANVAS_MIN_Y
            self._canvas_max_x = CANVAS_MAX_X
            self._canvas_max_y = CANVAS_MAX_Y

        # Convenience canvas helpers
        self._canvas_cx = (self._canvas_min_x + self._canvas_max_x) / 2
        self._canvas_cy = (self._canvas_min_y + self._canvas_max_y) / 2

        # Dynamic min spacing proportional to canvas size
        canvas_w = self._canvas_max_x - self._canvas_min_x
        self._min_spacing = max(MIN_SPACING, canvas_w * 0.015)

        # Distance/adjacency/separation targets scaled to the actual canvas.
        # The module-level constants were absolute pixels, which broke when
        # canvas size varies with spatial scale (far=300px on a 3200px canvas
        # is not "far" → distance constraints all failed).
        canvas_h = self._canvas_max_y - self._canvas_min_y
        _diag = (canvas_w ** 2 + canvas_h ** 2) ** 0.5
        self._dc_target = {
            "near": _diag * 0.03,
            "medium": _diag * 0.10,
            "far": _diag * 0.30,
            "very_far": _diag * 0.55,
        }
        self._adjacent_dist = max(60.0, _diag * 0.03)
        self._separation_dist = max(100.0, _diag * 0.06)

        # Compute chapter range for normalization
        chapters = [ch for ch in self.first_chapter.values() if ch > 0]
        self._min_chapter = min(chapters) if chapters else 1
        self._max_chapter = max(chapters) if chapters else 1

        # Compute direction hints for locations (weak positional preferences)
        from src.services.location_hint_service import batch_extract_direction_hints
        self._direction_hints = batch_extract_direction_hints(locations)

        # Separate non-geographic locations
        self._celestial: list[dict] = []
        self._underworld: list[dict] = []
        geo_locations = []
        for loc in locations:
            name = loc["name"]
            if _is_celestial(name):
                self._celestial.append(loc)
            elif _is_underworld(name):
                self._underworld.append(loc)
            else:
                geo_locations.append(loc)

        if self._celestial:
            logger.info("Separated %d celestial locations", len(self._celestial))
        if self._underworld:
            logger.info("Separated %d underworld locations", len(self._underworld))

        self.all_locations = geo_locations  # only geographic for solver

        # Name → tier lookup for tier-aware child placement radii.
        self._name_tier = {
            loc["name"]: loc.get("tier", "city") for loc in locations
        }

        # Build parent -> children mapping (for all locations including non-geo)
        self._parent_map: dict[str, str | None] = {}
        for loc in locations:
            self._parent_map[loc["name"]] = loc.get("parent")

        self.children: dict[str, list[str]] = {}
        self.roots: list[str] = []
        all_names = {loc["name"] for loc in locations}
        for name, parent in self._parent_map.items():
            if _is_non_geographic(name):
                continue
            if parent and parent in all_names and not _is_non_geographic(parent):
                self.children.setdefault(parent, []).append(name)
            else:
                self.roots.append(name)

        # Select locations for the solver: keep the most important ones
        self._select_solver_locations()

        # Pre-compute chapter array for vectorized energy functions
        self._chapter_arr = np.array(
            [self.first_chapter.get(n, 0) for n in self.loc_names],
            dtype=np.float64,
        )

    def _select_solver_locations(self) -> None:
        """Choose which locations go into the constraint solver vs hierarchy placement."""
        # Collect names referenced in constraints
        constrained_names: set[str] = set()
        for c in self.constraints:
            constrained_names.add(c["source"])
            constrained_names.add(c["target"])

        # Score each location: constrained > user-overridden > high-mention > others
        scored: list[tuple[float, dict]] = []
        for loc in self.all_locations:
            name = loc["name"]
            score = loc.get("mention_count", 0)
            if name in constrained_names:
                score += 10000  # always include constrained locations
            if name in self.user_overrides:
                score += 5000
            # Bonus for root/high-level locations (they anchor the layout)
            # Continent-tier roots get very high priority — they define the
            # macro structure and must always be included in the solver.
            level = loc.get("level", 0)
            tier = loc.get("tier", "")
            if level == 0 and tier == "continent":
                score += 20000  # always include continent roots
            elif level == 0:
                score += 2000   # roots anchor the layout
            elif level == 1:
                score += 500
            scored.append((score, loc))

        scored.sort(key=lambda x: -x[0])

        # Dynamic solver capacity: min(80, total) — allows more locations in solver
        max_solver = min(_DEFAULT_MAX_SOLVER_LOCATIONS, len(self.all_locations))
        solver_locs = [loc for _, loc in scored[:max_solver]]

        self.locations = solver_locs
        self.loc_names = [loc["name"] for loc in solver_locs]
        self.loc_index = {name: i for i, name in enumerate(self.loc_names)}
        self.n = len(self.loc_names)

        # Remaining locations to be placed via hierarchy
        solver_set = set(self.loc_names)
        self._remaining = [loc for loc in self.all_locations if loc["name"] not in solver_set]

        logger.info(
            "Selected %d / %d locations for solver (%d constrained, %d remaining)",
            self.n, len(self.all_locations), len(constrained_names), len(self._remaining),
        )

    def solve(self) -> tuple[dict[str, tuple[float, float]], str, dict | None]:
        """Solve layout. Returns (name->coords, layout_mode, satisfaction_or_None)."""
        if len(self.constraints) < 3 or self.n < 2:
            logger.info(
                "Insufficient constraints (%d) or locations (%d), using hierarchy layout",
                len(self.constraints), self.n,
            )
            layout = self._hierarchy_layout()
            self._place_remaining(layout)
            return layout, "hierarchy", None

        logger.info(
            "Solving layout for %d locations with %d constraints",
            self.n, len(self.constraints),
        )

        # ── Two-phase layout: deterministic hierarchy skeleton + local
        # sibling refinement ──────────────────────────────────────────────
        # Phase 1: the hierarchy skeleton guarantees parent-child containment
        # (the one structure every novel shares) without any solver.
        skeleton = self._hierarchy_layout()

        # Phase 2: refine only sibling constraints (same-parent pairs) via DE.
        # Children are bounds-locked near their parent's skeleton position so
        # the hierarchy can never break, and contains constraints are dropped
        # from the energy (already guaranteed). This removes the structural
        # constraint conflicts that capped global-solving satisfaction at
        # ~20-30% on real novels.
        parent_of = self._parent_map
        sibling_constraints = []
        for c in self.constraints:
            if c["source"] not in self.loc_index or c["target"] not in self.loc_index:
                continue
            if parent_of.get(c["source"]) != parent_of.get(c["target"]):
                continue
            if c["relation_type"] == "contains":
                continue  # guaranteed by skeleton + bounds
            sibling_constraints.append(c)

        if len(sibling_constraints) < 3:
            logger.info(
                "Only %d sibling constraints, keeping deterministic hierarchy skeleton",
                len(sibling_constraints),
            )
            self._place_remaining(skeleton)
            return skeleton, "hierarchy", None

        logger.info(
            "Two-phase: hierarchy skeleton + %d sibling constraints",
            len(sibling_constraints),
        )

        # Build bounds: children locked near their parent's skeleton position.
        bounds = []
        for name in self.loc_names:
            if name in self.user_overrides:
                ox, oy = self.user_overrides[name]
                bounds.extend([(ox - 0.1, ox + 0.1), (oy - 0.1, oy + 0.1)])
                continue
            pname = parent_of.get(name)
            if pname and pname in skeleton and pname in self.loc_index:
                px, py = skeleton[pname]
                radius = self._get_parent_radius(self.loc_index[pname])
                # Lock children within the strict contains radius so the
                # satisfaction check (dist <= radius * 1.2) stays passable.
                r = max(radius * 1.2, self._min_spacing * 2)
                bounds.extend([(px - r, px + r), (py - r, py + r)])
            elif name in self._location_region_bounds:
                rx1, ry1, rx2, ry2 = self._location_region_bounds[name]
                bounds.extend([(rx1, rx2), (ry1, ry2)])
            else:
                bounds.extend([
                    (self._canvas_min_x, self._canvas_max_x),
                    (self._canvas_min_y, self._canvas_max_y),
                ])

        # Scale solver budget based on problem size.
        # Previous budget (50-200 iters, popsize 5-8) left ~20-30% constraint
        # satisfaction on real novels; raising it converges much better while
        # still finishing in ~1s thanks to the layout cache.
        maxiter = max(100, min(400, 8000 // max(self.n, 1)))
        popsize = max(8, min(12, 400 // max(self.n, 1)))  # DE requires S > 4

        # Seed population: skeleton coords + perturbed variants (DE init).
        # Starting from the deterministic skeleton keeps children near parents
        # and lets DE only nudge sibling orientation.
        skel_vec = np.array(
            [skeleton.get(name, (self._canvas_cx, self._canvas_cy)) for name in self.loc_names],
            dtype=np.float64,
        ).reshape(-1)
        rng = np.random.default_rng(42)
        seed_population = [skel_vec]
        scale = (self._canvas_max_x - self._canvas_min_x) * 0.05
        for _ in range(max(popsize - 1, 1)):
            perturbed = skel_vec + rng.normal(0, scale, size=skel_vec.shape)
            # Clamp to bounds
            for i, (lo, hi) in enumerate(bounds):
                perturbed[i] = min(max(perturbed[i], lo), hi)
            seed_population.append(perturbed)
        # Keep skeleton drift penalty available inside _energy
        self._skeleton_vec = skel_vec

        try:
            result = differential_evolution(
                self._energy,
                bounds=bounds,
                args=(sibling_constraints,),
                maxiter=maxiter,
                popsize=popsize,
                tol=1e-4,
                seed=42,
                polish=False,
                init=seed_population,
            )
            coords = result.x.reshape(-1, 2)
            layout = {
                name: (float(coords[i, 0]), float(coords[i, 1]))
                for i, name in enumerate(self.loc_names)
            }
            satisfaction = self._calculate_satisfaction(coords)
            logger.info(
                "Two-phase solver converged: energy=%.2f, iter=%d, satisfaction=%.1f%%",
                result.fun, result.nit, satisfaction["total_satisfaction"] * 100,
            )
            self._place_remaining(layout)
            return layout, "constraint", satisfaction
        except Exception:
            logger.exception("Constraint solver failed, falling back to hierarchy")
            layout = self._hierarchy_layout()
            self._place_remaining(layout)
            return layout, "hierarchy", None

    @staticmethod
    def progressive_solve(
        locations: list[dict],
        constraints: list[dict],
        user_overrides: dict[str, tuple[float, float]] | None = None,
        first_chapter: dict[str, int] | None = None,
        location_region_bounds: dict[str, tuple[float, float, float, float]] | None = None,
        canvas_bounds: tuple[float, float, float, float] | None = None,
    ) -> tuple[dict[str, tuple[float, float]], str, dict | None]:
        """Progressive batched solving for large constraint sets.

        If >_DEFAULT_MAX_SOLVER_LOCATIONS constrained locations exist, solves in batches:
        batch 1 (top priority) → lock positions → batch 2 → ... until all
        constrained locations are solver-optimized.
        """
        # Count constrained locations
        constrained_names: set[str] = set()
        for c in constraints:
            constrained_names.add(c["source"])
            constrained_names.add(c["target"])

        loc_names = {loc["name"] for loc in locations}
        constrained_in_locs = constrained_names & loc_names

        if len(constrained_in_locs) <= _DEFAULT_MAX_SOLVER_LOCATIONS:
            # Single batch is sufficient
            solver = ConstraintSolver(
                locations, constraints,
                user_overrides=user_overrides,
                first_chapter=first_chapter,
                location_region_bounds=location_region_bounds,
                canvas_bounds=canvas_bounds,
            )
            return solver.solve()

        logger.info(
            "Progressive solve: %d constrained locations > cap %d, using batched solving",
            len(constrained_in_locs), _DEFAULT_MAX_SOLVER_LOCATIONS,
        )

        fixed: dict[str, tuple[float, float]] = {}
        final_layout: dict[str, tuple[float, float]] = {}
        final_mode = "hierarchy"
        final_satisfaction = None
        batch = 0

        while True:
            batch += 1
            solver = ConstraintSolver(
                locations, constraints,
                user_overrides=user_overrides,
                first_chapter=first_chapter,
                location_region_bounds=location_region_bounds,
                canvas_bounds=canvas_bounds,
                fixed_positions=fixed if fixed else None,
            )

            # Check if there are still unsolved constrained locations
            solved_names = set(fixed.keys())
            unsolved_constrained = constrained_in_locs - solved_names - set(user_overrides or {})
            if not unsolved_constrained or batch > 5:
                # Final batch: solve and break
                layout, mode, satisfaction = solver.solve()
                final_layout.update(layout)
                final_mode = mode
                final_satisfaction = satisfaction
                break

            layout, mode, satisfaction = solver.solve()
            final_layout.update(layout)
            final_mode = mode
            final_satisfaction = satisfaction

            # Lock newly solved positions for next batch
            new_fixed = {
                name: coords for name, coords in layout.items()
                if name in constrained_in_locs and name not in fixed
            }
            if not new_fixed:
                break  # No progress — avoid infinite loop
            fixed.update(new_fixed)
            logger.info(
                "Progressive batch %d: solved %d, total fixed %d / %d constrained",
                batch, len(new_fixed), len(fixed), len(constrained_in_locs),
            )

        return final_layout, final_mode, final_satisfaction

    def _place_remaining(self, layout: dict[str, tuple[float, float]]) -> None:
        """Place locations not included in the solver using chapter-proximity heuristics.

        Strategy:
        1. User overrides take priority.
        2. If parent is in layout: jitter around parent.
        3. Otherwise: find solved locations from the same or nearby chapters
           and place near their centroid with isotropic circular scatter.
        4. Last resort: random position within canvas bounds using name hash.
        """
        # Build chapter->solved_locations lookup for proximity placement
        chapter_locs: dict[int, list[str]] = {}
        for name in layout:
            ch = self.first_chapter.get(name, 0)
            if ch > 0:
                chapter_locs.setdefault(ch, []).append(name)

        # Scale jitter radius with canvas size
        canvas_w = self._canvas_max_x - self._canvas_min_x
        canvas_h = self._canvas_max_y - self._canvas_min_y
        base_jitter = max(30, min(canvas_w, canvas_h) * 0.04)

        orphan_idx = 0  # for jittering orphans that share positions

        for loc in self._remaining:
            name = loc["name"]
            if name in layout:
                continue
            if name in self.user_overrides:
                layout[name] = self.user_overrides[name]
                continue

            parent = self._parent_map.get(name)
            if parent and parent in layout:
                px, py = layout[parent]
                children_here = self.children.get(parent, [])
                idx = children_here.index(name) if name in children_here else 0
                n_children = max(len(children_here), 1)
                # Sunflower seed distribution: golden angle + varying radius
                # fills the circular area organically instead of a ring perimeter
                golden_angle = math.pi * (3 - math.sqrt(5))  # ≈ 137.5°
                frac = (idx + 0.5) / n_children  # 0..1
                # Adaptive radius: scale with sqrt(n_children) for better spread
                # v0.68: tighter spread to keep children near parent (was 0.3 max → 0.12)
                adaptive_r = base_jitter * max(0.6, math.sqrt(n_children / 8))
                max_r = min(canvas_w, canvas_h) * 0.12
                adaptive_r = min(adaptive_r, max_r)
                r = adaptive_r * (0.3 + 0.7 * math.sqrt(frac)) + 8 * loc.get("level", 0)
                angle = idx * golden_angle
                x = max(self._canvas_min_x, min(self._canvas_max_x, px + r * math.cos(angle)))
                y = max(self._canvas_min_y, min(self._canvas_max_y, py + r * math.sin(angle)))
                layout[name] = (x, y)
                continue

            # Chapter-proximity: find solved locations from same or nearby chapters
            ch = self.first_chapter.get(name, 0)
            centroid = self._find_chapter_centroid(ch, layout, chapter_locs)

            if centroid is not None:
                cx, cy = centroid
                # Isotropic circular scatter: golden angle + varying radius
                jitter_angle = orphan_idx * 2.4  # golden angle ≈ 137.5°
                jitter_r = base_jitter + base_jitter * 0.3 * (orphan_idx % 8)
                x = cx + jitter_r * math.cos(jitter_angle)
                y = cy + jitter_r * math.sin(jitter_angle)
            else:
                # Last resort: hash-based position within canvas bounds
                hv = (hash(name) & 0x7FFFFFFF) % 10000 / 10000.0
                hv2 = (hash(name + "_y") & 0x7FFFFFFF) % 10000 / 10000.0
                x = self._canvas_min_x + canvas_w * 0.1 + hv * canvas_w * 0.8
                y = self._canvas_min_y + canvas_h * 0.1 + hv2 * canvas_h * 0.8
                # Small golden-angle jitter to avoid exact overlap with other hash-placed
                jitter_angle = orphan_idx * 2.4
                jitter_r = base_jitter * 0.3
                x += jitter_r * math.cos(jitter_angle)
                y += jitter_r * math.sin(jitter_angle)

            layout[name] = (
                max(self._canvas_min_x, min(self._canvas_max_x, x)),
                max(self._canvas_min_y, min(self._canvas_max_y, y)),
            )
            orphan_idx += 1

        # Place non-geographic locations in dedicated zones
        self._place_non_geographic(layout)

    def _find_chapter_centroid(
        self,
        chapter: int,
        layout: dict[str, tuple[float, float]],
        chapter_locs: dict[int, list[str]],
    ) -> tuple[float, float] | None:
        """Find the centroid of solved locations from the same or nearby chapters."""
        if chapter <= 0:
            return None

        # Search in expanding window: same chapter, then +/-1, +/-2, etc.
        for window in range(0, 6):
            nearby = []
            for ch in range(chapter - window, chapter + window + 1):
                for loc_name in chapter_locs.get(ch, []):
                    if loc_name in layout:
                        nearby.append(layout[loc_name])
            if nearby:
                cx = sum(p[0] for p in nearby) / len(nearby)
                cy = sum(p[1] for p in nearby) / len(nearby)
                return (cx, cy)
        return None

    def _place_non_geographic(self, layout: dict[str, tuple[float, float]]) -> None:
        """Place celestial and underworld locations in dedicated zones."""
        w = self._canvas_max_x - self._canvas_min_x
        # Celestial: top of map (small Y in SVG)
        for i, loc in enumerate(self._celestial):
            name = loc["name"]
            if name in self.user_overrides:
                layout[name] = self.user_overrides[name]
                continue
            x = self._canvas_min_x + (i + 1) * w / (len(self._celestial) + 1)
            y = self._canvas_min_y + 15
            layout[name] = (x, y)

        # Underworld: bottom of map (large Y in SVG)
        for i, loc in enumerate(self._underworld):
            name = loc["name"]
            if name in self.user_overrides:
                layout[name] = self.user_overrides[name]
                continue
            x = self._canvas_min_x + (i + 1) * w / (len(self._underworld) + 1)
            y = self._canvas_max_y - 15
            layout[name] = (x, y)

    def _energy(self, coords_flat: np.ndarray, constraints: list[dict]) -> float:
        """Energy function to minimize."""
        coords = coords_flat.reshape(-1, 2)
        e = 0.0

        for c in constraints:
            si = self.loc_index.get(c["source"])
            ti = self.loc_index.get(c["target"])
            if si is None or ti is None:
                continue

            rtype = c["relation_type"]
            value = c["value"]
            # Dual-track confidence: prefer numeric score, fall back to string rank
            cs = c.get("confidence_score")
            weight = max(cs * 3.0, 0.3) if cs is not None else _CONF_RANK.get(c.get("confidence", "medium"), 2)

            if rtype == "direction":
                e += self._e_direction(coords, si, ti, value) * weight
            elif rtype == "distance":
                e += self._e_distance(coords, si, ti, value, c.get("distance_class")) * weight
            elif rtype == "contains":
                e += self._e_contains(coords, si, ti) * weight
            elif rtype == "adjacent":
                e += self._e_adjacent(coords, si, ti) * weight
            elif rtype == "separated_by":
                e += self._e_separated(coords, si, ti) * weight
            elif rtype == "in_between":
                # source=A (middle), target=B (endpoint1), value=C name (endpoint2)
                ci = self.loc_index.get(value)
                if ci is not None:
                    e += self._e_in_between(coords, si, ti, ci) * weight
            elif rtype == "travel_path":
                wps = c.get("waypoints") or []
                indices = [si]
                for wp in wps:
                    wi = self.loc_index.get(wp)
                    if wi is not None:
                        indices.append(wi)
                indices.append(ti)
                e += self._e_travel_path(coords, indices) * weight
            elif rtype == "travel_sequence":
                # Character movement within a chapter does NOT imply spatial
                # adjacency — long-distance travel is common (北京→云南 in one
                # chapter). Keep only a very weak pull so this derived signal
                # never outvotes explicit direction/distance constraints.
                e += self._e_adjacent(coords, si, ti) * 0.25
            elif rtype == "cluster":
                e += self._e_cluster(coords, si, ti) * weight

        # Skeleton drift: stay near the deterministic hierarchy position so
        # child nodes don't wander away from their parents mid-optimization.
        _skel = getattr(self, "_skeleton_vec", None)
        if _skel is not None:
            _drift = np.sum((coords_flat - _skel) ** 2)
            _canvas_scale = max(
                (self._canvas_max_x - self._canvas_min_x) ** 2
                + (self._canvas_max_y - self._canvas_min_y) ** 2,
                1.0,
            )
            e += (_drift / _canvas_scale) * 300

        # Anti-overlap penalty (vectorized)
        e += self._e_overlap(coords)

        # Uniform spread: repulsion weight scales with location count
        # More locations → stronger repulsion to prevent clustering
        _spread_w = 0.3 + 0.2 * min(1.0, self.n / 100)
        e += self._e_uniform_spread(coords) * _spread_w

        # Narrative order: weight scales with location count
        _narr_w = 0.05 + 0.05 * min(1.0, self.n / 50)
        e += self._e_narrative_order(coords) * _narr_w

        # Direction hints: weak preference for locations with directional names
        e += self._e_direction_hints(coords) * 0.3

        return e

    def _e_uniform_spread(self, coords: np.ndarray) -> float:
        """Uniform spread repulsion: penalize locations closer than the ideal spacing.

        Computes an ideal spacing from the canvas area and number of locations,
        then applies a smooth quadratic penalty for pairs closer than that.
        Longer range and smoother falloff than _e_overlap.
        """
        if self.n < 2:
            return 0.0

        area = (self._canvas_max_x - self._canvas_min_x) * (self._canvas_max_y - self._canvas_min_y)
        ideal = math.sqrt(area / max(self.n, 1)) * 0.8

        # Pairwise distances
        diff = coords[:, np.newaxis, :] - coords[np.newaxis, :, :]
        dist = np.sqrt((diff ** 2).sum(axis=2))

        triu_idx = np.triu_indices(self.n, k=1)
        pairwise = dist[triu_idx]

        # Smooth repulsion: (1 - d/ideal)^2 when d < ideal
        violations = np.maximum(0.0, 1.0 - pairwise / ideal)
        return float(np.sum(violations ** 2)) * DIRECTION_MARGIN ** 2 * 2

    def _e_narrative_order(self, coords: np.ndarray) -> float:
        """Weak narrative order energy: tie-breaker using Euclidean distance (vectorized).

        - Locations appearing in nearby chapters (gap < 5) but placed far apart
          get a light penalty.
        - Locations appearing in distant chapters (gap > total/2) but placed
          very close together get a light penalty.
        """
        if self._max_chapter <= self._min_chapter or self.n < 2:
            return 0.0

        ch_range = self._max_chapter - self._min_chapter
        half_range = ch_range / 2

        canvas_diag = math.sqrt(
            (self._canvas_max_x - self._canvas_min_x) ** 2
            + (self._canvas_max_y - self._canvas_min_y) ** 2
        )
        if canvas_diag < 1.0:
            return 0.0

        # Vectorized pairwise computation
        ch = self._chapter_arr  # pre-computed in __init__
        triu_i, triu_j = np.triu_indices(self.n, k=1)

        # Filter pairs where both have valid chapters
        valid = (ch[triu_i] > 0) & (ch[triu_j] > 0)
        if not np.any(valid):
            return 0.0

        vi, vj = triu_i[valid], triu_j[valid]
        ch_gaps = np.abs(ch[vi] - ch[vj])

        diff = coords[vi] - coords[vj]
        dists = np.sqrt((diff ** 2).sum(axis=1))
        norm_dists = dists / canvas_diag

        # Nearby chapters but far apart
        near_mask = (ch_gaps < 5) & (norm_dists > 0.5)
        penalty_near = np.sum((norm_dists[near_mask] - 0.5) ** 2)

        # Distant chapters but very close
        far_mask = (ch_gaps > half_range) & (norm_dists < 0.1)
        penalty_far = np.sum((0.1 - norm_dists[far_mask]) ** 2)

        count = int(np.sum(near_mask) + np.sum(far_mask))
        if count == 0:
            return 0.0

        return float(penalty_near + penalty_far) / count * DIRECTION_MARGIN ** 2 * 5

    def _e_direction_hints(self, coords: np.ndarray) -> float:
        """Weak energy term: locations with directional names prefer the expected zone.

        E.g., "东海" prefers the east half of the canvas, "西域" prefers the west half.
        This is a soft hint, not a hard constraint.
        """
        if not self._direction_hints:
            return 0.0

        # Map direction to expected normalized position (0-1)
        # x: 0=west, 1=east; y: 0=north (top), 1=south (bottom) — SVG convention
        _HINT_TARGETS: dict[str, tuple[float, float]] = {
            "east": (0.75, 0.5),
            "west": (0.25, 0.5),
            "north": (0.5, 0.25),
            "south": (0.5, 0.75),
            "center": (0.5, 0.5),
        }

        w = self._canvas_max_x - self._canvas_min_x
        h = self._canvas_max_y - self._canvas_min_y
        if w < 1 or h < 1:
            return 0.0

        penalty = 0.0
        count = 0
        for i, name in enumerate(self.loc_names):
            hint = self._direction_hints.get(name)
            if hint is None:
                continue
            target = _HINT_TARGETS.get(hint)
            if target is None:
                continue

            # Normalize current position
            nx = (coords[i, 0] - self._canvas_min_x) / w
            ny = (coords[i, 1] - self._canvas_min_y) / h

            # Only penalize the axis relevant to the hint
            tx, ty = target
            if hint in ("east", "west"):
                penalty += (nx - tx) ** 2
            elif hint in ("north", "south"):
                penalty += (ny - ty) ** 2
            else:
                penalty += (nx - tx) ** 2 + (ny - ty) ** 2
            count += 1

        if count > 0:
            penalty = penalty / count * DIRECTION_MARGIN ** 2 * 5

        return penalty

    def _e_direction(
        self, coords: np.ndarray, si: int, ti: int, value: str
    ) -> float:
        """Direction penalty: source should be in the specified direction from target."""
        vec = _DIRECTION_VECTORS.get(value)
        if vec is None:
            return 0.0

        dx = coords[si, 0] - coords[ti, 0]
        dy = coords[si, 1] - coords[ti, 1]

        penalty = 0.0
        if vec[0] != 0:  # x-axis constraint
            expected_sign = vec[0]
            violation = -expected_sign * dx + DIRECTION_MARGIN
            if violation > 0:
                penalty += (violation / DIRECTION_MARGIN) ** 2 * 100
        if vec[1] != 0:  # y-axis constraint
            expected_sign = vec[1]
            violation = -expected_sign * dy + DIRECTION_MARGIN
            if violation > 0:
                penalty += (violation / DIRECTION_MARGIN) ** 2 * 100

        return penalty

    # distance_class → target canvas distance mapping
    _DC_TARGET: dict[str, float] = {
        "near": 60,      # DEFAULT_NEAR_DIST
        "medium": 150,
        "far": 300,       # DEFAULT_FAR_DIST
        "very_far": 400,
    }

    def _e_distance(
        self, coords: np.ndarray, si: int, ti: int, value: str,
        distance_class: str | None = None,
    ) -> float:
        """Distance penalty: actual distance should match parsed target distance.

        Prefers structured distance_class when available (near/medium/far/very_far)
        over free-text parsing, as it's more reliable.
        """
        if distance_class and distance_class in self._dc_target:
            target_dist = self._dc_target[distance_class]
        else:
            target_dist = parse_distance(value)
        if target_dist <= 0:
            return 0.0
        actual = np.linalg.norm(coords[si] - coords[ti])
        return ((actual - target_dist) / target_dist) ** 2 * 100

    def _get_parent_radius(self, si: int) -> float:
        """Get containment radius based on the parent (source) location's tier."""
        tier = self.locations[si].get("tier", "city") if si < len(self.locations) else "city"
        return PARENT_RADIUS_BY_TIER.get(tier, PARENT_RADIUS)

    def _e_contains(self, coords: np.ndarray, si: int, ti: int) -> float:
        """Containment penalty: target (child) should be within parent radius.

        Normalized: raw pixel violation² previously reached ~1e6 for far
        pairs, dwarfing every other penalty and starving direction/distance
        constraints in the DE optimization.
        """
        dist = np.linalg.norm(coords[si] - coords[ti])
        radius = self._get_parent_radius(si)
        violation = max(0.0, dist - radius)
        return (violation / max(radius, 1.0)) ** 2 * 100

    def _e_adjacent(self, coords: np.ndarray, si: int, ti: int) -> float:
        """Adjacency penalty: locations should be relatively close."""
        dist = np.linalg.norm(coords[si] - coords[ti])
        return ((dist - self._adjacent_dist) / self._adjacent_dist) ** 2 * 50

    def _e_separated(self, coords: np.ndarray, si: int, ti: int) -> float:
        """Separation penalty: locations should be far enough apart."""
        dist = np.linalg.norm(coords[si] - coords[ti])
        violation = max(0.0, self._separation_dist - dist)
        return (violation / self._separation_dist) ** 2 * 100

    def _e_in_between(
        self, coords: np.ndarray, ai: int, bi: int, ci: int
    ) -> float:
        """In-between penalty: A should lie near the midpoint of B and C."""
        midpoint = (coords[bi] + coords[ci]) / 2.0
        dist = np.linalg.norm(coords[ai] - midpoint)
        return (dist / max(self._adjacent_dist, 1.0)) ** 2 * 50

    def _e_travel_path(self, coords: np.ndarray, indices: list[int]) -> float:
        """Travel path penalty: waypoints should maintain topological order.

        Penalizes backward movement along the path: if a segment (pi→pi+1)
        moves against the overall source→target direction, a quadratic penalty
        is applied.  Returns 0.0 if fewer than 3 points (no intermediate
        waypoints to constrain).
        """
        k = len(indices)
        if k < 3:
            return 0.0
        pts = coords[indices]
        v_main = pts[-1] - pts[0]
        main_len = np.linalg.norm(v_main)
        if main_len < 1e-6:
            return 0.0
        v_norm = v_main / main_len
        penalty = 0.0
        for i in range(k - 1):
            v_seg = pts[i + 1] - pts[i]
            proj = float(np.dot(v_seg, v_norm))
            if proj < 0:
                penalty += (proj / main_len) ** 2
        return penalty * 50

    def _e_cluster(self, coords: np.ndarray, si: int, ti: int) -> float:
        """Cluster penalty: grouped locations should stay close together."""
        dist = float(np.linalg.norm(coords[si] - coords[ti]))
        if dist <= CLUSTER_DIST:
            return 0.0
        return ((dist - CLUSTER_DIST) / CLUSTER_DIST) ** 2 * 50

    # ── Constraint satisfaction checks (bool, for quality metrics) ──

    def _is_satisfied_direction(self, coords: np.ndarray, si: int, ti: int, value: str) -> bool:
        vec = _DIRECTION_VECTORS.get(value)
        if vec is None:
            return True
        dx = coords[si, 0] - coords[ti, 0]
        dy = coords[si, 1] - coords[ti, 1]
        if vec[0] != 0 and vec[0] * dx < -DIRECTION_MARGIN:
            return False
        if vec[1] != 0 and vec[1] * dy < -DIRECTION_MARGIN:
            return False
        return True

    def _is_satisfied_distance(
        self, coords: np.ndarray, si: int, ti: int, value: str,
        distance_class: str | None = None,
    ) -> bool:
        if distance_class and distance_class in self._dc_target:
            target = self._dc_target[distance_class]
        else:
            target = parse_distance(value)
        if target <= 0:
            return True
        actual = float(np.linalg.norm(coords[si] - coords[ti]))
        return abs(actual - target) <= target * 0.3

    def _is_satisfied_contains(self, coords: np.ndarray, si: int, ti: int) -> bool:
        radius = self._get_parent_radius(si)
        dist = float(np.linalg.norm(coords[si] - coords[ti]))
        return dist <= radius * 1.2

    def _is_satisfied_adjacent(self, coords: np.ndarray, si: int, ti: int) -> bool:
        dist = float(np.linalg.norm(coords[si] - coords[ti]))
        return self._adjacent_dist * 0.5 <= dist <= self._adjacent_dist * 1.5

    def _is_satisfied_separated(self, coords: np.ndarray, si: int, ti: int) -> bool:
        dist = float(np.linalg.norm(coords[si] - coords[ti]))
        return dist >= self._separation_dist * 0.8

    def _is_satisfied_in_between(self, coords: np.ndarray, ai: int, bi: int, ci: int) -> bool:
        midpoint = (coords[bi] + coords[ci]) / 2.0
        dist = float(np.linalg.norm(coords[ai] - midpoint))
        return dist <= self._adjacent_dist

    def _is_satisfied_travel_path(self, coords: np.ndarray, indices: list[int]) -> bool:
        if len(indices) < 3:
            return True
        pts = coords[indices]
        v_main = pts[-1] - pts[0]
        main_len = float(np.linalg.norm(v_main))
        if main_len < 1e-6:
            return True
        v_norm = v_main / main_len
        for i in range(len(indices) - 1):
            if float(np.dot(pts[i + 1] - pts[i], v_norm)) < 0:
                return False
        return True

    def _is_satisfied_cluster(self, coords: np.ndarray, si: int, ti: int) -> bool:
        dist = float(np.linalg.norm(coords[si] - coords[ti]))
        return dist <= CLUSTER_DIST * 1.2

    def _calculate_satisfaction(self, coords_2d: np.ndarray) -> dict:
        """Post-solve constraint satisfaction metrics."""
        by_type: dict[str, dict] = {}
        constrained_locs: set[str] = set()
        satisfied_locs: set[str] = set()

        for c in self.constraints:
            si = self.loc_index.get(c["source"])
            ti = self.loc_index.get(c["target"])
            if si is None or ti is None:
                continue
            rtype = c["relation_type"]

            if rtype not in by_type:
                by_type[rtype] = {"total": 0, "satisfied": 0}
            by_type[rtype]["total"] += 1
            constrained_locs.add(c["source"])
            constrained_locs.add(c["target"])

            # Dispatch satisfaction check by type
            satisfied = False
            if rtype == "direction":
                satisfied = self._is_satisfied_direction(coords_2d, si, ti, c["value"])
            elif rtype == "distance":
                satisfied = self._is_satisfied_distance(coords_2d, si, ti, c["value"], c.get("distance_class"))
            elif rtype == "contains":
                satisfied = self._is_satisfied_contains(coords_2d, si, ti)
            elif rtype == "adjacent":
                satisfied = self._is_satisfied_adjacent(coords_2d, si, ti)
            elif rtype == "travel_sequence":
                # Same as adjacent in the energy function (weak pull).
                satisfied = self._is_satisfied_adjacent(coords_2d, si, ti)
            elif rtype == "separated_by":
                satisfied = self._is_satisfied_separated(coords_2d, si, ti)
            elif rtype == "in_between":
                ci = self.loc_index.get(c.get("value", ""))
                if ci is not None:
                    satisfied = self._is_satisfied_in_between(coords_2d, si, ti, ci)
                else:
                    satisfied = True  # missing third point → vacuously satisfied
            elif rtype == "travel_path":
                wps = c.get("waypoints") or []
                indices = [si]
                for wp in wps:
                    wi = self.loc_index.get(wp)
                    if wi is not None:
                        indices.append(wi)
                indices.append(ti)
                satisfied = self._is_satisfied_travel_path(coords_2d, indices)
            elif rtype == "cluster":
                satisfied = self._is_satisfied_cluster(coords_2d, si, ti)

            if satisfied:
                by_type[rtype]["satisfied"] += 1
                satisfied_locs.add(c["source"])
                satisfied_locs.add(c["target"])

        total_constraints = sum(v["total"] for v in by_type.values())
        satisfied_constraints = sum(v["satisfied"] for v in by_type.values())

        for v in by_type.values():
            v["satisfaction"] = v["satisfied"] / v["total"] if v["total"] > 0 else 1.0

        constrained_in_solver = constrained_locs & set(self.loc_names)

        return {
            "total_satisfaction": satisfied_constraints / total_constraints if total_constraints > 0 else 1.0,
            "by_type": by_type,
            "constrained_locations": len(constrained_in_solver),
            "unconstrained_locations": self.n - len(constrained_in_solver),
            "total_constraints": total_constraints,
            "satisfied_constraints": satisfied_constraints,
            "constrained_location_names": list(satisfied_locs),
        }

    def _e_overlap(self, coords: np.ndarray) -> float:
        """Anti-overlap: penalize locations that are too close (vectorized)."""
        if self.n < 2:
            return 0.0
        # Pairwise distances via broadcasting
        diff = coords[:, np.newaxis, :] - coords[np.newaxis, :, :]  # (n, n, 2)
        dist = np.sqrt((diff ** 2).sum(axis=2))  # (n, n)
        # Upper triangle only (avoid double-counting and self-distance)
        triu_idx = np.triu_indices(self.n, k=1)
        violations = np.maximum(0.0, self._min_spacing - dist[triu_idx])
        return float(np.sum(violations ** 2))

    # Cardinal direction → canvas position (normalized 0-1 coords)
    _CARDINAL_POS: dict[str, tuple[float, float]] = {
        "east":  (0.80, 0.50),
        "west":  (0.20, 0.50),
        "north": (0.50, 0.20),
        "south": (0.50, 0.80),
    }

    def _hierarchy_layout(self) -> dict[str, tuple[float, float]]:
        """Fallback: concentric circle layout based on parent-child hierarchy."""
        layout: dict[str, tuple[float, float]] = {}

        if not self.loc_names:
            return layout

        # Use user overrides first
        for name, (x, y) in self.user_overrides.items():
            if name in self.loc_index:
                layout[name] = (x, y)

        # Place roots using sunflower seed distribution
        unplaced_roots = [r for r in self.roots if r not in layout]
        if not unplaced_roots and not layout:
            # No hierarchy at all — place everything in a spiral
            return self._spiral_layout()

        w = self._canvas_max_x - self._canvas_min_x
        h = self._canvas_max_y - self._canvas_min_y

        # Cardinal direction-aware placement: roots with direction hints
        # (e.g., 东胜神洲→east) are placed at cardinal canvas positions
        # instead of a tight sunflower circle.
        cardinal_roots: list[str] = []
        non_cardinal_roots: list[str] = []
        for name in unplaced_roots:
            hint = self._direction_hints.get(name)
            if hint in self._CARDINAL_POS:
                cardinal_roots.append(name)
            else:
                non_cardinal_roots.append(name)

        for name in cardinal_roots:
            hint = self._direction_hints[name]
            fx, fy = self._CARDINAL_POS[hint]
            layout[name] = (
                self._canvas_min_x + fx * w,
                self._canvas_min_y + fy * h,
            )

        # Remaining roots: sunflower seed around center
        radius = min(w, h) * 0.2
        golden_angle = math.pi * (3 - math.sqrt(5))  # ≈ 137.5°
        n_roots = max(len(non_cardinal_roots), 1)
        for i, name in enumerate(non_cardinal_roots):
            frac = (i + 0.5) / n_roots
            r = radius * (0.3 + 0.7 * math.sqrt(frac))
            angle = i * golden_angle
            x = self._canvas_cx + r * math.cos(angle)
            y = self._canvas_cy + r * math.sin(angle)
            layout[name] = (x, y)

        # Place children around their parents
        self._place_children(layout, self.roots, child_radius=radius * 0.5)

        # Place any remaining unplaced locations
        unplaced = [n for n in self.loc_names if n not in layout]
        if unplaced:
            r = min(w, h) * 0.35
            n_unplaced = max(len(unplaced), 1)
            for i, name in enumerate(unplaced):
                frac = (i + 0.5) / n_unplaced
                ri = r * (0.3 + 0.7 * math.sqrt(frac))
                angle = i * golden_angle
                layout[name] = (self._canvas_cx + ri * math.cos(angle), self._canvas_cy + ri * math.sin(angle))

        return layout

    def _place_children(
        self,
        layout: dict[str, tuple[float, float]],
        parents: list[str],
        child_radius: float,
    ) -> None:
        """Recursively place children around their parent positions.

        The placement radius follows the parent's tier (PARENT_RADIUS_BY_TIER)
        so children land within the strict contains satisfaction radius
        (dist <= radius * 1.2) — making the skeleton itself pass the contains
        check, with DE only nudging siblings afterwards.
        """
        golden_angle = math.pi * (3 - math.sqrt(5))  # ≈ 137.5°
        canvas_w = self._canvas_max_x - self._canvas_min_x
        canvas_h = self._canvas_max_y - self._canvas_min_y
        for parent in parents:
            children = self.children.get(parent, [])
            if not children:
                continue
            px, py = layout.get(parent, (self._canvas_cx, self._canvas_cy))
            n = len(children)
            # Tier-aware radius: match the contains check for this parent.
            p_tier = self._name_tier.get(parent, "city")
            tier_radius = PARENT_RADIUS_BY_TIER.get(p_tier, PARENT_RADIUS)
            effective_radius = tier_radius * max(1.0, math.sqrt(n / 8))
            effective_radius = min(effective_radius, min(canvas_w, canvas_h) * 0.3)
            for i, child in enumerate(children):
                if child in layout:
                    continue
                # Sunflower seed distribution: fills circle area organically
                frac = (i + 0.5) / n
                r = effective_radius * (0.3 + 0.7 * math.sqrt(frac))
                angle = i * golden_angle
                cx = px + r * math.cos(angle)
                cy = py + r * math.sin(angle)
                # Clamp to canvas
                cx = max(self._canvas_min_x, min(self._canvas_max_x, cx))
                cy = max(self._canvas_min_y, min(self._canvas_max_y, cy))
                layout[child] = (cx, cy)
            self._place_children(layout, children, child_radius * 0.6)

    def _force_directed_seed(
        self,
        bounds: list[tuple[float, float]],
        constraints: list[dict],
        popsize: int,
    ) -> np.ndarray:
        """Generate an initial population for DE using force-directed simulation.

        Returns ndarray of shape (popsize, 2*n):
        - Row 0: force-directed result (physics-simulated positions)
        - Rows 1..popsize-1: random positions (to maintain DE diversity)
        """
        n = self.n
        dim = 2 * n

        # Start from hierarchy layout positions
        hierarchy = self._hierarchy_layout()
        positions = np.zeros((n, 2), dtype=np.float64)
        for i, name in enumerate(self.loc_names):
            if name in hierarchy:
                positions[i] = hierarchy[name]
            else:
                # Center of bounds for this location
                positions[i, 0] = (bounds[2 * i][0] + bounds[2 * i][1]) / 2
                positions[i, 1] = (bounds[2 * i + 1][0] + bounds[2 * i + 1][1]) / 2

        # Identify fixed locations (user overrides)
        fixed = np.array(
            [name in self.user_overrides for name in self.loc_names],
            dtype=bool,
        )

        # Compute ideal spacing for repulsion
        area = (self._canvas_max_x - self._canvas_min_x) * (
            self._canvas_max_y - self._canvas_min_y
        )
        ideal_spacing = math.sqrt(area / max(n, 1)) * 0.8

        # Pre-parse constraint pairs with direction vectors
        parsed_constraints: list[tuple[int, int, str, str, float, list[str] | None]] = []
        for c in constraints:
            si = self.loc_index.get(c["source"])
            ti = self.loc_index.get(c["target"])
            if si is None or ti is None:
                continue
            cs = c.get("confidence_score")
            weight = max(cs * 3.0, 0.3) if cs is not None else _CONF_RANK.get(c.get("confidence", "medium"), 2)
            parsed_constraints.append(
                (si, ti, c["relation_type"], c.get("value", ""), weight, c.get("waypoints"))
            )

        # Run 80 iterations of spring-force simulation
        velocities = np.zeros_like(positions)
        damping = 0.85
        dt = 1.0

        for _ in range(80):
            forces = np.zeros_like(positions)

            # ── Attraction: constraints pull locations toward satisfaction ──
            for si, ti, rtype, value, weight, wps in parsed_constraints:
                diff = positions[ti] - positions[si]
                dist = np.linalg.norm(diff)
                if dist < 1e-6:
                    continue
                direction = diff / dist

                if rtype == "contains":
                    # Pull child toward parent if too far
                    radius = self._get_parent_radius(si)
                    if dist > radius:
                        force_mag = (dist - radius) * 0.1 * weight
                        forces[ti] -= direction * force_mag
                        if not fixed[si]:
                            forces[si] += direction * force_mag * 0.3
                elif rtype in ("adjacent", "travel_sequence"):
                    # Pull toward ADJACENT_DIST
                    force_mag = (dist - ADJACENT_DIST) * 0.05 * weight
                    forces[si] += direction * force_mag
                    forces[ti] -= direction * force_mag
                elif rtype == "direction":
                    vec = _DIRECTION_VECTORS.get(value)
                    if vec is not None:
                        # Nudge source in expected direction relative to target
                        target_offset = np.array([
                            vec[0] * DIRECTION_MARGIN * 2,
                            vec[1] * DIRECTION_MARGIN * 2,
                        ], dtype=np.float64)
                        desired = positions[ti] + target_offset
                        force = (desired - positions[si]) * 0.03 * weight
                        forces[si] += force
                elif rtype == "separated_by":
                    if dist < SEPARATION_DIST:
                        force_mag = (SEPARATION_DIST - dist) * 0.1 * weight
                        forces[si] -= direction * force_mag
                        forces[ti] += direction * force_mag
                elif rtype == "cluster":
                    if dist > CLUSTER_DIST:
                        force_mag = (dist - CLUSTER_DIST) * 0.05 * weight
                        forces[si] += direction * force_mag
                        forces[ti] -= direction * force_mag
                elif rtype == "travel_path" and wps:
                    # Nudge waypoints to maintain topological order along s→t
                    indices = [si]
                    for wp in wps:
                        wi = self.loc_index.get(wp)
                        if wi is not None:
                            indices.append(wi)
                    indices.append(ti)
                    if len(indices) >= 3:
                        s_pos = positions[indices[0]]
                        t_pos = positions[indices[-1]]
                        v_main = t_pos - s_pos
                        ml = np.linalg.norm(v_main)
                        if ml > 1e-6:
                            v_n = v_main / ml
                            for idx_i in range(len(indices) - 1):
                                seg = positions[indices[idx_i + 1]] - positions[indices[idx_i]]
                                proj = float(np.dot(seg, v_n))
                                if proj < 0:
                                    nudge = v_n * abs(proj) * 0.03 * weight
                                    forces[indices[idx_i + 1]] += nudge
                                    forces[indices[idx_i]] -= nudge

            # ── Repulsion: O(n²) pairwise repulsion ──
            for i in range(n):
                for j in range(i + 1, n):
                    diff = positions[j] - positions[i]
                    dist = np.linalg.norm(diff)
                    if dist < 1e-6:
                        dist = 1e-6
                        diff = np.random.randn(2) * 1e-6
                    if dist < ideal_spacing:
                        repulsion = ((ideal_spacing - dist) / ideal_spacing) ** 2
                        force_mag = repulsion * ideal_spacing * 0.1
                        direction = diff / dist
                        forces[i] -= direction * force_mag
                        forces[j] += direction * force_mag

            # Zero out forces on fixed locations
            forces[fixed] = 0.0

            # Update velocities and positions
            velocities = (velocities + forces * dt) * damping
            positions += velocities * dt

            # Boundary clamping
            for i in range(n):
                positions[i, 0] = np.clip(
                    positions[i, 0], bounds[2 * i][0], bounds[2 * i][1]
                )
                positions[i, 1] = np.clip(
                    positions[i, 1], bounds[2 * i + 1][0], bounds[2 * i + 1][1]
                )

        # Build seed population: row 0 = force-directed, rest = random
        seed = np.empty((popsize, dim), dtype=np.float64)
        seed[0] = positions.flatten()

        # Fill remaining rows with random positions within bounds
        rng = np.random.RandomState(42)
        bounds_arr = np.array(bounds)  # (2*n, 2)
        lows = bounds_arr[:, 0]
        highs = bounds_arr[:, 1]
        for row in range(1, popsize):
            seed[row] = lows + rng.random(dim) * (highs - lows)

        return seed

    def _spiral_layout(self) -> dict[str, tuple[float, float]]:
        """Place all locations in a spiral pattern from center."""
        layout: dict[str, tuple[float, float]] = {}
        for i, name in enumerate(self.loc_names):
            if name in self.user_overrides:
                layout[name] = self.user_overrides[name]
                continue
            angle = i * 2.4  # golden angle
            r = 30 + 15 * math.sqrt(i)
            x = self._canvas_cx + r * math.cos(angle)
            y = self._canvas_cy + r * math.sin(angle)
            layout[name] = (
                max(self._canvas_min_x, min(self._canvas_max_x, x)),
                max(self._canvas_min_y, min(self._canvas_max_y, y)),
            )
        return layout


# ── Terrain Generation ─────────────────────────────

# Biome colors based on location type keywords
_BIOME_COLORS: list[tuple[list[str], tuple[int, int, int]]] = [
    (["山", "峰", "岭", "崖", "岩"], (160, 140, 120)),    # warm stone brown
    (["河", "湖", "海", "泉", "潭", "溪", "池"], (140, 165, 175)),  # pale blue-gray water
    (["林", "森", "丛", "木"], (120, 145, 110)),            # dark olive green
    (["城", "镇", "村", "坊", "集"], (195, 180, 155)),      # pale parchment
    (["沙", "漠", "荒"], (185, 168, 140)),                   # dust sand
    (["沼", "泽"], (110, 125, 100)),                         # dark moss green
]
_DEFAULT_BIOME = (170, 180, 150)  # pale grey-green plains
