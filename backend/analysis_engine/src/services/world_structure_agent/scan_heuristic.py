"""信号扫描与启发式更新(由原 world_structure_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class ScanHeuristicMixin:
    def _scan_signals(
        self,
        chapter_num: int,
        chapter_text: str,
        fact: ChapterFact,
    ) -> list[WorldBuildingSignal]:
        """Detect world-building signals from raw text and ChapterFact."""
        signals: list[WorldBuildingSignal] = []

        signals.extend(self._scan_region_division(chapter_num, chapter_text))
        signals.extend(self._scan_layer_transition(chapter_num, chapter_text))
        signals.extend(self._scan_instance_entry(chapter_num, chapter_text))
        signals.extend(self._scan_macro_geography(chapter_num, fact))
        signals.extend(self._scan_world_declarations(chapter_num, fact))

        return signals

    def _scan_region_division(
        self, chapter_num: int, text: str,
    ) -> list[WorldBuildingSignal]:
        signals: list[WorldBuildingSignal] = []

        # Keyword scan
        for kw in _REGION_DIV_KEYWORDS:
            for m in re.finditer(re.escape(kw), text):
                signals.append(WorldBuildingSignal(
                    signal_type="region_division",
                    chapter=chapter_num,
                    raw_text_excerpt=self._extract_excerpt(text, m.start()),
                    extracted_facts=[f"关键词命中: {kw}"],
                    confidence="medium",
                ))

        # Regex pattern scan
        for m in _REGION_DIV_PATTERN.finditer(text):
            signals.append(WorldBuildingSignal(
                signal_type="region_division",
                chapter=chapter_num,
                raw_text_excerpt=self._extract_excerpt(text, m.start()),
                extracted_facts=[f"模式命中: {m.group()}"],
                confidence="high",
            ))

        return self._dedup_signals(signals)

    def _scan_layer_transition(
        self, chapter_num: int, text: str,
    ) -> list[WorldBuildingSignal]:
        signals: list[WorldBuildingSignal] = []

        for kw in _LAYER_TRANS_KEYWORDS:
            for m in re.finditer(re.escape(kw), text):
                signals.append(WorldBuildingSignal(
                    signal_type="layer_transition",
                    chapter=chapter_num,
                    raw_text_excerpt=self._extract_excerpt(text, m.start()),
                    extracted_facts=[f"关键词命中: {kw}"],
                    confidence="high",
                ))

        for kw in _LAYER_TRANS_LOC_KEYWORDS:
            for m in re.finditer(re.escape(kw), text):
                signals.append(WorldBuildingSignal(
                    signal_type="layer_transition",
                    chapter=chapter_num,
                    raw_text_excerpt=self._extract_excerpt(text, m.start()),
                    extracted_facts=[f"地点关键词命中: {kw}"],
                    confidence="medium",
                ))

        return self._dedup_signals(signals)

    def _scan_instance_entry(
        self, chapter_num: int, text: str,
    ) -> list[WorldBuildingSignal]:
        signals: list[WorldBuildingSignal] = []

        for kw in _INSTANCE_ENTRY_KEYWORDS:
            for m in re.finditer(re.escape(kw), text):
                signals.append(WorldBuildingSignal(
                    signal_type="instance_entry",
                    chapter=chapter_num,
                    raw_text_excerpt=self._extract_excerpt(text, m.start()),
                    extracted_facts=[f"关键词命中: {kw}"],
                    confidence="medium",
                ))

        for m in _INSTANCE_TYPE_PATTERN.finditer(text):
            # Only count if surrounded by entry-like context
            start = max(0, m.start() - 10)
            context = text[start:m.end()]
            if any(verb in context for verb in ("进", "入", "闯", "踏")):
                signals.append(WorldBuildingSignal(
                    signal_type="instance_entry",
                    chapter=chapter_num,
                    raw_text_excerpt=self._extract_excerpt(text, m.start()),
                    extracted_facts=[f"类型模式命中: {m.group()}"],
                    confidence="low",
                ))

        return self._dedup_signals(signals)

    def _scan_macro_geography(
        self, chapter_num: int, fact: ChapterFact,
    ) -> list[WorldBuildingSignal]:
        signals: list[WorldBuildingSignal] = []

        for loc in fact.locations:
            loc_type = loc.type or ""
            if any(suffix in loc_type for suffix in _MACRO_GEO_SUFFIXES):
                signals.append(WorldBuildingSignal(
                    signal_type="macro_geography",
                    chapter=chapter_num,
                    raw_text_excerpt=f"{loc.name} (type={loc_type})",
                    extracted_facts=[f"宏观地点: {loc.name}"],
                    confidence="high",
                ))

        return signals

    def _scan_world_declarations(
        self, chapter_num: int, fact: ChapterFact,
    ) -> list[WorldBuildingSignal]:
        """Convert LLM-extracted world_declarations into WorldBuildingSignals."""
        signals: list[WorldBuildingSignal] = []

        for decl in fact.world_declarations:
            # Map declaration_type to signal_type
            signal_type_map = {
                "region_division": "region_division",
                "layer_exists": "layer_transition",
                "portal": "layer_transition",
                "region_position": "macro_geography",
            }
            signal_type = signal_type_map.get(decl.declaration_type)
            if signal_type is None:
                continue

            extracted = []
            if isinstance(decl.content, dict):
                for k, v in decl.content.items():
                    extracted.append(f"{k}: {v}")

            signals.append(WorldBuildingSignal(
                signal_type=signal_type,
                chapter=chapter_num,
                raw_text_excerpt=decl.narrative_evidence[:200],
                extracted_facts=extracted,
                confidence=decl.confidence,
            ))

        return signals

    # ── Heuristic updates ────────────────────────────────────────

    def _apply_heuristic_updates(
        self, chapter_num: int, fact: ChapterFact,
    ) -> None:
        """Apply keyword-based heuristics to assign locations to layers/regions."""
        assert self.structure is not None

        # Uber-root exemption: names like "天下" are generic but valid as hierarchy root
        uber_root_name = self._find_uber_root(self.structure.location_parents)

        for loc in fact.locations:
            name = loc.name
            loc_type = loc.type or ""

            # ── Layer assignment ─────────────────────────────
            # Skip if user has an override for this location's layer
            if ("location_layer", name) not in self._overridden_keys:
                assigned_layer = self._detect_layer(name, loc_type)
                if assigned_layer is not None:
                    self._ensure_layer_exists(assigned_layer)
                    self.structure.location_layer_map[name] = assigned_layer
                elif name not in self.structure.location_layer_map:
                    # Default to overworld
                    self.structure.location_layer_map[name] = "overworld"

            # ── Instance candidate detection ─────────────────
            # Only detect genuinely separate spaces (秘境, 洞天, 幻境 etc.),
            # NOT ordinary buildings (洞府, 府邸).
            # All instances go to a single "pockets" layer instead of per-name layers.
            if (
                self._is_instance_detection_enabled()
                and (
                    any(kw in name for kw in _INSTANCE_NAME_KEYWORDS)
                    or any(kw in loc_type for kw in _INSTANCE_TYPE_KEYWORDS)
                )
            ):
                _POCKETS_LAYER_ID = "pockets"
                if not self._has_layer(_POCKETS_LAYER_ID):
                    self.structure.layers.append(MapLayer(
                        layer_id=_POCKETS_LAYER_ID,
                        name="副本/秘境",
                        layer_type=LayerType.pocket,
                        description="秘境、禁地、洞天、幻境等独立空间",
                    ))
                self.structure.location_layer_map[name] = _POCKETS_LAYER_ID

            # ── Region assignment ────────────────────────────
            # Skip if user has an override for this location's region
            if ("location_region", name) not in self._overridden_keys:
                self._assign_region(name, loc_type, loc.parent)

            # ── Tier classification (only if not already set) ──
            if name not in self.structure.location_tiers:
                parent = loc.parent
                level = 0
                if parent and parent in self.structure.location_layer_map:
                    level = 1  # has a parent → at least level 1
                tier = self._classify_tier(name, loc_type, parent, level)
                self.structure.location_tiers[name] = tier

            # ── Icon classification (only if not already set) ──
            if name not in self.structure.location_icons:
                icon = self._classify_icon(name, loc_type)
                self.structure.location_icons[name] = icon

            # ── Peer pair accumulation ──
            if loc.peers:
                for peer_name in loc.peers:
                    if peer_name and peer_name != loc.name and (
                        peer_name in self.structure.location_tiers
                        or peer_name in self._parent_votes
                    ):
                        self._peer_pairs.add(frozenset({loc.name, peer_name}))

            # ── Parent vote accumulation ──
            # Skip generic locations — they pollute hierarchy with noise.
            # Exempt uber-root both as child name and as parent (so locations
            # like 维扬 with only parent=天下 don't become orphans).
            # Uber-root votes are capped later to avoid drowning specific parents.
            # Peer vote suppression: if child and parent are known peers, weight ÷ 3.
            if loc.parent and loc.name != loc.parent:
                if (not _is_generic_location(loc.name) or loc.name == uber_root_name) and \
                   (not _is_generic_location(loc.parent) or loc.parent == uber_root_name):
                    pair_key = frozenset({loc.name, loc.parent})
                    if pair_key in self._peer_pairs:
                        self._parent_votes.setdefault(loc.name, Counter())[loc.parent] += 0.33
                    else:
                        self._parent_votes.setdefault(loc.name, Counter())[loc.parent] += 1

        # ── Chapter primary setting → parent inference ──
        # Identify the "primary setting" of this chapter (the highest-tier setting
        # location), then give weak parent votes (weight=1) from co-occurring
        # orphan locations to the primary setting. Accumulates across chapters.
        setting_candidates = [
            loc for loc in fact.locations
            if loc.role == "setting" and (
                not _is_generic_location(loc.name) or loc.name == uber_root_name
            )
        ]
        primary_setting = None
        if setting_candidates:
            best_rank = 999
            for loc in setting_candidates:
                suf = _get_suffix_rank(loc.name)
                rank = suf if suf is not None else TIER_ORDER.get(
                    self.structure.location_tiers.get(loc.name, "city"), 4)
                if rank < best_rank:
                    best_rank = rank
                    primary_setting = loc.name
        elif fact.locations:
            # Fallback for old data without role: use first non-generic location
            for loc in fact.locations:
                if not _is_generic_location(loc.name) or loc.name == uber_root_name:
                    primary_setting = loc.name
                    break

        # Skip realm/fantasy primary settings to prevent dream chapters
        # from polluting real-world hierarchy.
        if primary_setting and not _is_realm_location(primary_setting):
            _p_suf = _get_suffix_rank(primary_setting)
            p_rank = _p_suf if _p_suf is not None else TIER_ORDER.get(
                self.structure.location_tiers.get(primary_setting, "city"), 4)
            for loc in fact.locations:
                name = loc.name
                if name == primary_setting or loc.parent:
                    continue
                if _is_generic_location(name) and name != uber_root_name:
                    continue
                if loc.role in ("referenced", "boundary"):
                    continue
                _c_suf = _get_suffix_rank(name)
                c_rank = _c_suf if _c_suf is not None else TIER_ORDER.get(
                    self.structure.location_tiers.get(name, "city"), 4)
                if c_rank <= p_rank:
                    continue  # child should not be bigger or same tier as primary setting
                self._parent_votes.setdefault(name, Counter())[primary_setting] += 2

        # Accumulate contains relationships as parent votes
        # Contains direction validation: LLM frequently inverts the direction,
        # writing "A contains B" when meaning "A is inside B".
        # Primary signal: suffix rank (name morphology). Fallback: tier comparison.
        for sr in fact.spatial_relationships:
            if sr.relation_type == "contains" and sr.source != sr.target:
                source, target = sr.source, sr.target
                # Skip generic locations (exempt uber-root)
                if (_is_generic_location(source) and source != uber_root_name) or \
                   (_is_generic_location(target) and target != uber_root_name):
                    continue
                # Defensive weight: reduced from {3,2,1} to {2,1,1}
                # because contains direction is unreliable from LLM
                weight = {"high": 2, "medium": 1, "low": 1}.get(sr.confidence, 1)
                # Direction validation: unified effective rank (suffix > tier)
                source_suf = _get_suffix_rank(source)
                target_suf = _get_suffix_rank(target)
                src_rank_eff = source_suf if source_suf is not None else TIER_ORDER.get(
                    self.structure.location_tiers.get(source, "city"), 4)
                tgt_rank_eff = target_suf if target_suf is not None else TIER_ORDER.get(
                    self.structure.location_tiers.get(target, "city"), 4)
                if src_rank_eff > tgt_rank_eff:
                    source, target = target, source
                elif src_rank_eff == tgt_rank_eff:
                    # Name containment heuristic for tiebreak
                    if source.startswith(target) and len(source) > len(target):
                        source, target = target, source
                    elif not (target.startswith(source) and len(target) > len(source)):
                        weight = 1
                # source is container (parent), target is contained (child)
                self._parent_votes.setdefault(target, Counter())[source] += weight

        # ── Adjacent / Direction / In-between → parent propagation votes ──
        # These non-contains spatial relationships indicate spatial proximity.
        # If A is adjacent/direction to B and B already has a parent candidate C,
        # propagate a weak vote A→C (weight=1). This allows locations near each
        # other to inherit hierarchy from their neighbors.
        for sr in fact.spatial_relationships:
            if sr.relation_type not in ("adjacent", "direction", "in_between"):
                continue
            source, target = sr.source, sr.target
            if source == target:
                continue
            if (_is_generic_location(source) and source != uber_root_name) or \
               (_is_generic_location(target) and target != uber_root_name):
                continue
            # Bidirectional propagation: if either has a parent, share with the other
            for from_loc, to_loc in [(source, target), (target, source)]:
                from_votes = self._parent_votes.get(from_loc)
                if not from_votes:
                    continue
                best_parent, best_count = from_votes.most_common(1)[0]
                if best_parent and best_parent != to_loc and best_count >= 2:
                    # Weak vote — must not exceed direct parent declaration weight
                    self._parent_votes.setdefault(to_loc, Counter())[best_parent] += 1

        # ── Name containment parent inference ──
        # If "石圪节公社" and "石圪节" both exist, the longer one is likely
        # the administrative parent of the shorter one (or they're the same).
        # Give implicit votes so hierarchy forms even without explicit parent.
        all_known = set(self.structure.location_tiers.keys())
        for loc in fact.locations:
            name = loc.name
            if _is_generic_location(name) and name != uber_root_name:
                continue
            for other in all_known:
                if name == other or (_is_generic_location(other) and other != uber_root_name):
                    continue
                # Longer name starts with shorter: longer is likely child
                # e.g., "石圪节公社" starts with "石圪节" but is actually the
                # PARENT (公社 > 镇/集镇). Use admin suffix to decide direction.
                if len(name) > len(other) and name.startswith(other):
                    # name is longer, e.g. "石圪节公社" starts with "石圪节"
                    suffix = name[len(other):]
                    if suffix in _ADMIN_TIER_MAP:
                        # suffix is admin term → longer name is admin parent
                        # "石圪节公社" is parent of "石圪节"
                        self._parent_votes.setdefault(other, Counter())[name] += 1
                    else:
                        # suffix is descriptive → longer name is child
                        # "黄原汽车站" is child of "黄原"
                        self._parent_votes.setdefault(name, Counter())[other] += 1

        # ── Learn type hierarchy from parent-child type pairs ──
        self._learn_type_hierarchy(fact)

    def _learn_type_hierarchy(self, fact: ChapterFact) -> None:
        """Learn type hierarchy from parent-child pairs in the current chapter.

        If location A (type=村) has parent B (type=镇), infer that "村" < "镇".
        Stored in WorldStructure.type_hierarchy for use by _classify_tier().
        """
        assert self.structure is not None

        # Vague types that shouldn't participate in type hierarchy learning
        _VAGUE_TYPES = {"区域", "地点", "地方", "位置", "场景"}

        # Build a name → type lookup from this chapter's locations
        loc_type_map: dict[str, str] = {}
        for loc in fact.locations:
            if loc.type and loc.type not in _VAGUE_TYPES:
                loc_type_map[loc.name] = loc.type

        for loc in fact.locations:
            if loc.parent and loc.type and loc.type not in _VAGUE_TYPES:
                parent_type = loc_type_map.get(loc.parent)
                if not parent_type:
                    continue
                if parent_type and parent_type != loc.type:
                    self.structure.type_hierarchy[loc.type] = parent_type

    def _classify_tier(
        self, name: str, loc_type: str, parent: str | None, level: int = 0,
        llm_tier: str = "",
    ) -> str:
        """Classify a location into a spatial tier using multi-signal fusion.

        Layer 0: World-level special cases.
        Layer 1: Name suffix matching (highest priority — name is reliable).
        Layer 2: Explicit type keyword matching (genre-ordered maps, skip vague types).
        Layer 3: Learned type hierarchy (from WorldStructure.type_hierarchy).
        Layer 4: Legacy heuristics (level-based fallback).
        Layer 5: Parent tier constraint (child cannot be >= parent).

        llm_tier: the tier previously stored by the LLM world-structure pass.
        Used only as a fallback when the deterministic layers (1-4) miss —
        deterministic suffix/type rules outrank LLM guesses (the LLM routinely
        mislabels 北京 as continent or 省 as kingdom).
        """
        assert self.structure is not None

        # Vague types that LLM uses as catch-all — treat as uninformative
        _VAGUE_TYPES = {"区域", "地点", "地方", "位置", "场景"}
        effective_type = "" if loc_type in _VAGUE_TYPES else loc_type

        # ── Layer 0: world-level & well-known special cases ──
        if any(kw in name for kw in ("三界", "天下")) or "世界" in loc_type:
            return LocationTier.world.value
        # v0.67.1: Celestial/mythological realm classification.
        # 天庭 is a continent-level celestial realm (containing 南天门/灵霄宝殿 etc.)
        # 天宫 is ambiguous (could be 天庭 synonym or a specific palace) → region
        # 四大部洲 is a collective noun ("the four continents"), not a single continent → region
        if name == "天庭":
            return LocationTier.continent.value
        if name in ("天宫", "四大部洲"):
            return LocationTier.region.value
        if name in ("大唐", "大宋", "大明", "大清", "大汉", "大秦", "大元"):
            return LocationTier.kingdom.value

        # ── Layer 0.5: PRC province/municipality knowledge ──
        # Hard lookup outranks suffix heuristics and LLM fallbacks.
        if name in _PRC_PROVINCES:
            if name in _PRC_MUNICIPALITIES:
                return LocationTier.city.value
            return LocationTier.region.value

        # ── Layer 1: name suffix matching (name is more reliable than LLM type) ──
        raw_tier: str | None = None
        for suffix, tier in _NAME_SUFFIX_TIER:
            if name.endswith(suffix):
                raw_tier = tier
                break

        # ── Layer 2: explicit type keyword matching ──
        if raw_tier is None and effective_type:
            # Choose map priority order based on genre
            genre = self.structure.novel_genre_hint
            if genre in ("realistic", "urban", "historical", "wuxia"):
                tier_maps = [_ADMIN_TIER_MAP, _FACILITY_TIER_MAP, _FANTASY_TIER_MAP]
            else:
                tier_maps = [_FANTASY_TIER_MAP, _FACILITY_TIER_MAP, _ADMIN_TIER_MAP]

            for tier_map in tier_maps:
                # Try longest-match first to avoid "市" matching inside "城市"
                for kw in sorted(tier_map.keys(), key=len, reverse=True):
                    if kw in effective_type:
                        raw_tier = tier_map[kw]
                        break
                if raw_tier:
                    break

        # ── Layer 3: learned type hierarchy ──
        if raw_tier is None and effective_type and hasattr(self.structure, "type_hierarchy"):
            th = self.structure.type_hierarchy
            if effective_type in th:
                parent_type = th[effective_type]
                parent_type_tier = self._type_to_tier(parent_type)
                if parent_type_tier:
                    raw_tier = self._tier_one_below(parent_type_tier)

        # ── Layer 4: legacy heuristics ──
        if raw_tier is None:
            # "国" in name (kingdom)
            if "国" in name:
                raw_tier = LocationTier.kingdom.value
            # site-level features
            elif any(kw in effective_type for kw in ("洞", "穴", "桥", "渡", "关", "隘", "泉", "潭", "崖")):
                raw_tier = LocationTier.site.value
            elif level >= 2:
                raw_tier = LocationTier.site.value
            elif llm_tier:
                pass  # stay None → Layer 4.5 picks up the LLM tier
            # region fallback for top-level locations with informative type
            elif level == 0 and parent is None and effective_type and not any(
                kw in effective_type for kw in ("城", "镇", "都", "村")
            ):
                # Orphan nodes with unrecognized type: default to site instead of
                # region to prevent inflating high-tier counts under 天下.
                raw_tier = LocationTier.site.value
            else:
                raw_tier = LocationTier.site.value

        # ── Layer 4.5: LLM tier fallback ──
        # Only when deterministic layers missed entirely. The LLM world-structure
        # pass routinely mislabels tiers (北京→continent, 省→kingdom), so its
        # value never overrides a deterministic hit.
        if raw_tier is None and llm_tier:
            raw_tier = llm_tier

        # ── Layer 5: parent tier constraint ──
        if parent and raw_tier:
            parent_tier = self.structure.location_tiers.get(parent)
            if parent_tier:
                parent_rank = TIER_ORDER.get(parent_tier, 3)
                child_rank = TIER_ORDER.get(raw_tier, 4)
                if child_rank < parent_rank:
                    # Child should not be bigger than or equal to parent — push down
                    raw_tier = _TIER_NAMES[min(parent_rank + 1, len(_TIER_NAMES) - 1)]

        return raw_tier

    @staticmethod
    def _type_to_tier(loc_type: str) -> str | None:
        """Look up a location type in all tier maps and return its tier."""
        for tier_map in [_ADMIN_TIER_MAP, _FANTASY_TIER_MAP, _FACILITY_TIER_MAP]:
            for kw in sorted(tier_map.keys(), key=len, reverse=True):
                if kw in loc_type:
                    return tier_map[kw]
        return None

    @staticmethod
    def _tier_one_below(tier: str) -> str:
        """Return the tier one level below the given tier."""
        rank = TIER_ORDER.get(tier, 3)
        return _TIER_NAMES[min(rank + 1, len(_TIER_NAMES) - 1)]

    @staticmethod
    def _classify_icon(name: str, loc_type: str) -> str:
        """Classify a location's icon type based on name/type heuristics."""
        # Use name + loc_type for matching, but also check name suffixes
        # when loc_type is vague (区域, 地点, etc.)
        _VAGUE_TYPES = {"区域", "地点", "地方", "位置", "场景"}
        effective_type = "" if loc_type in _VAGUE_TYPES else loc_type
        combined = name + effective_type

        # Name suffix hints (check first — name is reliable)
        if name.endswith(("省", "自治区")) or any(kw in effective_type for kw in ("省", "自治区", "直辖市")):
            return LocationIcon.city.value
        if name.endswith(("市", "州")) or any(kw in effective_type for kw in ("市", "州", "地区", "府", "道")):
            return LocationIcon.city.value
        if name.endswith(("县", "县城")) or any(kw in effective_type for kw in ("县", "区", "郡")):
            return LocationIcon.city.value
        # cities / settlements
        if any(kw in effective_type for kw in ("城", "镇", "都", "公社", "集镇", "街道", "乡")):
            return LocationIcon.city.value
        if name.endswith(("公社", "城")):
            return LocationIcon.city.value
        if any(kw in effective_type for kw in ("村", "寨", "庄", "屯", "大队", "生产队", "自然村")):
            return LocationIcon.village.value
        if name.endswith(("村", "庄")):
            return LocationIcon.village.value
        if any(kw in combined for kw in ("营", "帐")):
            return LocationIcon.camp.value
        # institutions / facilities
        if any(kw in effective_type for kw in ("学校", "医院", "工厂", "公司", "机关")):
            return LocationIcon.temple.value  # temple icon for institutional buildings
        if any(kw in effective_type for kw in ("车站", "码头", "渡口")):
            return LocationIcon.gate.value
        # nature
        if any(kw in combined for kw in ("山", "峰", "岭", "崖")):
            return LocationIcon.mountain.value
        if any(kw in combined for kw in ("林", "森")):
            return LocationIcon.forest.value
        if any(kw in combined for kw in ("海", "河", "湖", "泉", "潭")):
            return LocationIcon.water.value
        if any(kw in combined for kw in ("沙", "漠", "荒")):
            return LocationIcon.desert.value
        # structures
        if any(kw in combined for kw in ("寺", "庙", "观", "庵")):
            return LocationIcon.temple.value
        if any(kw in combined for kw in ("宫", "殿", "府")):
            return LocationIcon.palace.value
        if any(kw in combined for kw in ("洞", "穴", "窑洞")):
            return LocationIcon.cave.value
        if any(kw in combined for kw in ("塔", "阁", "楼")):
            return LocationIcon.tower.value
        if any(kw in combined for kw in ("关", "隘")):
            return LocationIcon.gate.value
        if any(kw in combined for kw in ("传送", "入口")):
            return LocationIcon.portal.value
        if any(kw in combined for kw in ("废", "墟", "遗迹")):
            return LocationIcon.ruins.value
        return LocationIcon.generic.value
