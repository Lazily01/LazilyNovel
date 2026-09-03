"""世界结构 Agent:核心编排类,按职责组合各 Mixin(由原单文件拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403
from .llm_ops import LlmOpsMixin
from .scan_heuristic import ScanHeuristicMixin
from .spatial_layers import SpatialLayersMixin
from .votes import VotesMixin
from .parent_votes import ParentVotesMixin
from .parent_resolution import ParentResolutionMixin

class WorldStructureAgent(
    LlmOpsMixin,
    ScanHeuristicMixin,
    SpatialLayersMixin,
    VotesMixin,
    ParentVotesMixin,
    ParentResolutionMixin,
):
    """Scans chapters for world-building signals and updates WorldStructure."""

    def __init__(self, novel_id: str, llm: Any | None = None) -> None:
        self.novel_id = novel_id
        self.structure: WorldStructure | None = None
        self._pending_signals: list[WorldBuildingSignal] = []
        self._llm = llm or get_llm_client()
        self._prompt_template: str | None = None
        self._llm_call_count: int = 0
        self._overridden_keys: set[tuple[str, str]] = set()
        self._parent_votes: dict[str, Counter] = {}  # child → Counter({parent: count})
        self._peer_pairs: set[frozenset[str]] = set()  # known peer/sibling pairs
        self._suspicious_pairs: list[dict] = []  # suspicious parent-child pairs for LLM reflection
        self._location_frequencies: Counter = Counter()  # location mention counts
        self._chapter_primary_settings: dict[int, str] = {}  # chapter_id → primary setting
        self._location_chapters: dict[str, list[int]] = {}  # location → [chapter_ids]

    def _detect_and_break_cycles(self, parents: dict[str, str]) -> int:
        """Detect and break cycles in parent map by removing weakest links."""
        broken = 0
        for start in list(parents.keys()):
            visited: dict[str, int] = {}
            current = start
            depth = 0
            while current in parents:
                if current in visited:
                    # Cycle found — break at current node
                    del parents[current]
                    broken += 1
                    break
                visited[current] = depth
                current = parents[current]
                depth += 1
                if depth > 50:
                    break
        return broken

    async def load_or_init(self) -> None:
        """Load existing WorldStructure from DB, or create default."""
        loaded = await world_structure_store.load(self.novel_id)
        if loaded is not None:
            self.structure = loaded
            logger.info("Loaded existing WorldStructure for %s", self.novel_id)
        else:
            self.structure = WorldStructure.create_default(self.novel_id)
            await world_structure_store.save(self.novel_id, self.structure)
            logger.info("Created default WorldStructure for %s", self.novel_id)
        # Load user override keys so we can skip them during LLM updates
        self._overridden_keys = await world_structure_override_store.get_overridden_keys(
            self.novel_id,
        )
        # Rebuild parent votes from existing facts (for pause/resume)
        self._parent_votes = await self._rebuild_parent_votes()

    async def process_chapter(
        self,
        chapter_num: int,
        chapter_text: str,
        fact: ChapterFact,
    ) -> None:
        """Main entry: scan signals + heuristic + optional LLM update."""
        try:
            if self.structure is None:
                await self.load_or_init()

            # Genre detection on early chapters
            if chapter_num <= 10 and self.structure is not None:
                self._detect_genre(chapter_text, fact)

            # Spatial scale detection after first 5 chapters
            if (
                chapter_num == 5
                and self.structure is not None
                and self.structure.spatial_scale is None
            ):
                scale = self._detect_spatial_scale()
                self.structure.spatial_scale = scale
                logger.info("Spatial scale detected: %s", scale)

            signals = self._scan_signals(chapter_num, chapter_text, fact)
            if signals:
                self._pending_signals.extend(signals)
                logger.debug(
                    "Chapter %d: detected %d world-building signals",
                    chapter_num, len(signals),
                )

            self._apply_heuristic_updates(chapter_num, fact)

            # LLM incremental update when trigger conditions are met
            if self._should_trigger_llm(chapter_num, signals, fact):
                await self._run_llm_update(chapter_num, signals, fact)

            # Resolve authoritative parents from accumulated votes
            if self._parent_votes:
                self.structure.location_parents = self._resolve_parents()

            # Consolidate hierarchy: reduce roots to single digits
            self.structure.location_parents, self.structure.location_tiers = (
                consolidate_hierarchy(
                    self.structure.location_parents,
                    self.structure.location_tiers,
                    novel_genre_hint=self.structure.novel_genre_hint,
                    parent_votes=self._parent_votes,
                )
            )

            # Parent layer propagation: child inherits parent's non-overworld layer.
            # Parent layer takes priority over keyword detection to fix mismatches
            # (e.g., "三颗太阳" keyword→solarsystem but parent→trisolaris).
            if self.structure.location_parents and self.structure.location_layer_map:
                changed = True
                max_passes = 5
                while changed and max_passes > 0:
                    changed = False
                    max_passes -= 1
                    for child, parent in self.structure.location_parents.items():
                        child_layer = self.structure.location_layer_map.get(child, "overworld")
                        parent_layer = self.structure.location_layer_map.get(parent, "overworld")
                        if parent_layer != "overworld" and child_layer != parent_layer:
                            self.structure.location_layer_map[child] = parent_layer
                            changed = True

            # Re-detect spatial scale with full data (override chapter-5 early guess)
            self.structure.spatial_scale = self._detect_spatial_scale()

            # Compute per-layer spatial scales
            for layer in self.structure.layers:
                if layer.layer_id == "overworld":
                    continue
                loc_count = sum(
                    1 for lid in self.structure.location_layer_map.values()
                    if lid == layer.layer_id
                )
                if loc_count > 0:
                    self.structure.layer_spatial_scales[layer.layer_id] = (
                        self._detect_layer_scale(loc_count)
                    )

            await world_structure_store.save(self.novel_id, self.structure)
        except Exception:
            logger.warning(
                "WorldStructureAgent.process_chapter failed for chapter %d, "
                "continuing with last known good state",
                chapter_num,
                exc_info=True,
            )

    # ── 轻量工具与只读属性 ──────────────────────────────────

    # ── Helpers ───────────────────────────────────────────────────

    @staticmethod
    def _extract_excerpt(text: str, pos: int) -> str:
        """Extract ≤200 char excerpt centered on pos."""
        start = max(0, pos - _EXCERPT_HALF)
        end = min(len(text), pos + _EXCERPT_HALF)
        return text[start:end]

    @staticmethod
    def _dedup_signals(
        signals: list[WorldBuildingSignal],
    ) -> list[WorldBuildingSignal]:
        """Remove signals with overlapping excerpts of the same type."""
        if len(signals) <= 1:
            return signals
        seen: set[str] = set()
        deduped: list[WorldBuildingSignal] = []
        for sig in signals:
            # Use first 60 chars of excerpt as dedup key
            key = f"{sig.signal_type}:{sig.raw_text_excerpt[:60]}"
            if key not in seen:
                seen.add(key)
                deduped.append(sig)
        return deduped

    @property
    def pending_signals(self) -> list[WorldBuildingSignal]:
        """Signals accumulated across chapters (consumed by LLM step)."""
        return self._pending_signals

    @property
    def llm_call_count(self) -> int:
        """Number of LLM calls made so far."""
        return self._llm_call_count