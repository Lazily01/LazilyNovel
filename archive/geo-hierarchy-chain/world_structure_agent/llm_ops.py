"""LLM 更新调用与操作应用(由原 world_structure_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403
from src.models.chapter_fact import ChapterFact  # noqa: F401  (注解运行时求值,必须导入)

class LlmOpsMixin:
    def _detect_genre(self, chapter_text: str, fact: ChapterFact) -> None:
        """Detect novel genre from chapter text keywords. Updates structure.novel_genre_hint."""
        assert self.structure is not None
        # Only detect once: skip if already confidently assigned
        if self.structure.novel_genre_hint and self.structure.novel_genre_hint != "unknown":
            return

        # Accumulate scores
        if not hasattr(self, "_genre_scores"):
            self._genre_scores: dict[str, int] = {g: 0 for g in _GENRE_KEYWORDS}

        # Scan chapter text for genre keywords
        for genre, keywords in _GENRE_KEYWORDS.items():
            for kw in keywords:
                if kw in chapter_text:
                    self._genre_scores[genre] += 1

        # Also scan concepts and location types from fact
        for concept in fact.new_concepts:
            for genre, keywords in _GENRE_KEYWORDS.items():
                if any(kw in concept.name or kw in concept.definition for kw in keywords):
                    self._genre_scores[genre] += 2

        # Determine best genre
        best_genre = max(self._genre_scores, key=lambda g: self._genre_scores[g])
        best_score = self._genre_scores[best_genre]

        if best_score >= _GENRE_MIN_SCORE:
            self.structure.novel_genre_hint = best_genre
            logger.info(
                "Genre detected: %s (score=%d, scores=%s)",
                best_genre, best_score, self._genre_scores,
            )

    def _is_instance_detection_enabled(self) -> bool:
        """Check if instance/pocket layer detection is enabled for this genre."""
        assert self.structure is not None
        genre = self.structure.novel_genre_hint
        # Urban/realistic novels: disable instance detection
        if genre in ("urban", "realistic"):
            return False
        return True

    # ── LLM trigger conditions ───────────────────────────────────

    def _should_trigger_llm(
        self,
        chapter_num: int,
        signals: list[WorldBuildingSignal],
        fact: ChapterFact,
    ) -> bool:
        """Determine whether to call LLM for world-structure update."""
        # Condition 1: first 5 chapters — always trigger
        if chapter_num <= 5:
            return True

        # Condition 2: any region_division signal
        if any(s.signal_type == "region_division" for s in signals):
            return True

        # Condition 3: layer_transition to a new (not yet existing) layer
        if any(s.signal_type == "layer_transition" for s in signals):
            assert self.structure is not None
            existing_layer_ids = {l.layer_id for l in self.structure.layers}
            for s in signals:
                if s.signal_type != "layer_transition":
                    continue
                # Check if any mentioned location keyword implies a new layer
                for kw in _LAYER_TRANS_LOC_KEYWORDS:
                    if kw in s.raw_text_excerpt:
                        implied = self._detect_layer(kw, "")
                        if implied and implied not in existing_layer_ids:
                            return True

        # Condition 4: 2+ new macro geography locations in this chapter
        macro_count = sum(
            1 for loc in fact.locations
            if any(s in (loc.type or "") for s in _MACRO_GEO_SUFFIXES)
        )
        if macro_count >= 2:
            return True

        # Condition 5: periodic check every 20 chapters
        if chapter_num % 20 == 0:
            return True

        return False

    # ── LLM update pipeline ──────────────────────────────────────

    async def _run_llm_update(
        self,
        chapter_num: int,
        signals: list[WorldBuildingSignal],
        fact: ChapterFact,
    ) -> None:
        """Call LLM and apply returned operations. Never raises."""
        try:
            operations = await self._call_llm_for_update(
                chapter_num, signals, fact,
            )
            if operations:
                self._apply_operations(operations)
                logger.info(
                    "Chapter %d: applied %d LLM operations to WorldStructure",
                    chapter_num, len(operations),
                )
        except Exception:
            logger.warning(
                "LLM world-structure update failed for chapter %d, "
                "keeping heuristic-only state",
                chapter_num,
                exc_info=True,
            )

    async def _call_llm_for_update(
        self,
        chapter_num: int,
        signals: list[WorldBuildingSignal],
        fact: ChapterFact,
    ) -> list[dict]:
        """Build prompt, call LLM, parse operations list."""
        if self._prompt_template is None:
            self._prompt_template = _load_update_prompt_template()

        assert self.structure is not None

        # Build prompt sections
        structure_summary = self._summarize_structure()
        signals_text = self._format_signals(signals)
        locations_text = self._format_locations(fact)
        spatial_text = self._format_spatial(fact)

        prompt = self._prompt_template.format(
            current_structure=structure_summary,
            signals=signals_text,
            locations=locations_text,
            spatial_relationships=spatial_text,
        )

        # Inject genre-aware guidance to prevent hallucinating inappropriate regions
        genre = self.structure.novel_genre_hint or "unknown"
        if genre in ("urban", "historical", "realistic"):
            prompt += (
                "\n\n**重要: 本小说为现实题材，不要创建奇幻/神话类的区域"
                "（如仙界、魔域等）。区域应基于现实地理（省份、城市、地区等）。**"
            )
        elif genre == "fantasy":
            prompt += "\n\n**本小说为奇幻题材，区域可以包含虚构的大陆、界域等。**"

        # Inject suspicious hierarchy relationships for LLM correction
        suspicious: list[str] = []
        for child, parent in self.structure.location_parents.items():
            child_tier = self.structure.location_tiers.get(child)
            parent_tier = self.structure.location_tiers.get(parent)
            if child_tier and parent_tier:
                if TIER_ORDER.get(parent_tier, 3) > TIER_ORDER.get(child_tier, 3):
                    suspicious.append(
                        f"{child}({child_tier}) ⊂ {parent}({parent_tier}) — 可能反转"
                    )
        if suspicious:
            prompt += (
                "\n\n⚠️ 以下层级关系可能有误，请用 SET_PARENT 修正：\n"
                + "\n".join(suspicious[:10])
            )

        system = "你是一个小说世界观构建专家。请严格按照 JSON 格式输出。"

        budget = get_budget()
        result, _usage = await self._llm.generate(
            system=system,
            prompt=prompt,
            format=_LLM_OUTPUT_SCHEMA,
            temperature=0.1,
            max_tokens=budget.ws_max_tokens,
            timeout=budget.ws_timeout,
            num_ctx=min(budget.context_window, 16384),
        )
        self._llm_call_count += 1

        if isinstance(result, str):
            logger.warning("LLM returned str instead of dict, attempting parse")
            result = json.loads(result)

        operations = result.get("operations", [])
        reasoning = result.get("reasoning", "")
        if reasoning:
            logger.debug("LLM reasoning: %s", reasoning[:200])

        return [op for op in operations if isinstance(op, dict)]

    def _summarize_structure(self) -> str:
        """Summarize current WorldStructure for LLM context (≤ 2000 tokens)."""
        assert self.structure is not None
        parts: list[str] = []

        # Layers summary
        parts.append("### 层 (Layers)")
        for layer in self.structure.layers:
            parts.append(
                f"- {layer.layer_id}: {layer.name} (type={layer.layer_type.value})"
            )
            for region in layer.regions:
                dir_str = f", direction={region.cardinal_direction}" if region.cardinal_direction else ""
                parts.append(
                    f"  - 区域: {region.name} (type={region.region_type or '?'}{dir_str})"
                )

        # Portals summary
        if self.structure.portals:
            parts.append("\n### 传送通道 (Portals)")
            for portal in self.structure.portals:
                parts.append(
                    f"- {portal.name}: {portal.source_layer} → {portal.target_layer}"
                )

        # Location maps (truncated)
        loc_layer = self.structure.location_layer_map
        if loc_layer:
            entries = list(loc_layer.items())[:_MAX_MAP_ENTRIES]
            parts.append(f"\n### 地点→层映射 (前{len(entries)}条)")
            for name, layer_id in entries:
                parts.append(f"- {name} → {layer_id}")

        loc_region = self.structure.location_region_map
        if loc_region:
            entries = list(loc_region.items())[:_MAX_MAP_ENTRIES]
            parts.append(f"\n### 地点→区域映射 (前{len(entries)}条)")
            for name, region_name in entries:
                parts.append(f"- {name} → {region_name}")

        return "\n".join(parts)

    def _format_signals(self, signals: list[WorldBuildingSignal]) -> str:
        if not signals and not self._pending_signals:
            return "（无信号）"
        # Include both current chapter signals and recent pending signals
        all_signals = signals + self._pending_signals[-10:]
        parts: list[str] = []
        for sig in all_signals[:15]:  # Cap at 15 signals for context budget
            parts.append(
                f"- [{sig.signal_type}] 第{sig.chapter}章 (置信度={sig.confidence}): "
                f"{sig.raw_text_excerpt[:200]}"
            )
        return "\n".join(parts) if parts else "（无信号）"

    @staticmethod
    def _format_locations(fact: ChapterFact) -> str:
        if not fact.locations:
            return "（无地点）"
        parts: list[str] = []
        for loc in fact.locations:
            parent = f", parent={loc.parent}" if loc.parent else ""
            desc = f", desc={loc.description[:50]}" if loc.description else ""
            parts.append(f"- {loc.name} (type={loc.type or '?'}{parent}{desc})")
        return "\n".join(parts)

    @staticmethod
    def _format_spatial(fact: ChapterFact) -> str:
        if not fact.spatial_relationships:
            return "（无空间关系）"
        parts: list[str] = []
        for sr in fact.spatial_relationships:
            parts.append(
                f"- {sr.source} → {sr.target}: {sr.relation_type}={sr.value} "
                f"(confidence={sr.confidence})"
            )
        return "\n".join(parts)

    # ── Operation application ────────────────────────────────────

    def _apply_operations(self, operations: list[dict]) -> None:
        """Apply a list of LLM-returned operations to self.structure."""
        for op in operations:
            op_type = op.get("op", "")
            try:
                if op_type == "ADD_REGION":
                    self._op_add_region(op)
                elif op_type == "ADD_LAYER":
                    self._op_add_layer(op)
                elif op_type == "ADD_PORTAL":
                    self._op_add_portal(op)
                elif op_type == "ASSIGN_LOCATION":
                    self._op_assign_location(op)
                elif op_type == "UPDATE_REGION":
                    self._op_update_region(op)
                elif op_type == "SET_TIER":
                    self._op_set_tier(op)
                elif op_type == "SET_ICON":
                    self._op_set_icon(op)
                elif op_type == "SET_PARENT":
                    self._op_set_parent(op)
                elif op_type == "NO_CHANGE":
                    pass
                else:
                    logger.warning("Unknown operation type: %s", op_type)
            except Exception:
                logger.warning(
                    "Failed to apply operation %s: %s",
                    op_type, op,
                    exc_info=True,
                )

    def _op_add_region(self, op: dict) -> None:
        assert self.structure is not None
        layer_id = op.get("layer_id", "overworld")
        name = op.get("name", "")
        if not name:
            return

        layer = self._get_layer(layer_id)
        if layer is None:
            logger.warning("ADD_REGION: layer %s not found", layer_id)
            return

        # Skip if region already exists
        if any(r.name == name for r in layer.regions):
            return

        layer.regions.append(WorldRegion(
            name=name,
            cardinal_direction=op.get("cardinal_direction"),
            region_type=op.get("region_type"),
            description=op.get("description", ""),
        ))
        # Also update region map
        self.structure.location_region_map[name] = name

    def _op_add_layer(self, op: dict) -> None:
        assert self.structure is not None
        name = op.get("name", "")
        if not name:
            return

        layer_type_str = op.get("layer_type", "pocket")
        if layer_type_str not in _VALID_LAYER_TYPES:
            layer_type_str = "pocket"

        # Generate layer_id from name
        layer_id = name.lower().replace(" ", "_")
        # Avoid duplicates
        if self._has_layer(layer_id):
            return

        self.structure.layers.append(MapLayer(
            layer_id=layer_id,
            name=name,
            layer_type=LayerType(layer_type_str),
            description=op.get("description", ""),
        ))

    def _op_add_portal(self, op: dict) -> None:
        assert self.structure is not None
        name = op.get("name", "")
        source_layer = op.get("source_layer", "")
        target_layer = op.get("target_layer", "")
        if not name or not source_layer or not target_layer:
            return

        # Skip if user has explicitly deleted this portal
        if ("delete_portal", name) in self._overridden_keys:
            return

        # Validate layers exist
        if not self._has_layer(source_layer) or not self._has_layer(target_layer):
            logger.warning(
                "ADD_PORTAL: source=%s or target=%s layer not found",
                source_layer, target_layer,
            )
            return

        self.structure.portals.append(Portal(
            name=name,
            source_layer=source_layer,
            source_location=op.get("source_location", ""),
            target_layer=target_layer,
            target_location=op.get("target_location", ""),
            is_bidirectional=op.get("is_bidirectional", True),
        ))

    def _op_assign_location(self, op: dict) -> None:
        assert self.structure is not None
        location_name = op.get("location_name", "")
        if not location_name:
            return

        region_name = op.get("region_name")
        layer_id = op.get("layer_id")

        # Skip if user has an override for this location's region
        if region_name and ("location_region", location_name) not in self._overridden_keys:
            self.structure.location_region_map[location_name] = region_name
        # Skip if user has an override for this location's layer
        if layer_id and self._has_layer(layer_id) and ("location_layer", location_name) not in self._overridden_keys:
            self.structure.location_layer_map[location_name] = layer_id

    def _op_update_region(self, op: dict) -> None:
        assert self.structure is not None
        layer_id = op.get("layer_id", "overworld")
        region_name = op.get("region_name", "")
        if not region_name:
            return

        layer = self._get_layer(layer_id)
        if layer is None:
            return

        for region in layer.regions:
            if region.name == region_name:
                if "cardinal_direction" in op and op["cardinal_direction"]:
                    region.cardinal_direction = op["cardinal_direction"]
                if "region_type" in op and op["region_type"]:
                    region.region_type = op["region_type"]
                if "description" in op and op["description"]:
                    region.description = op["description"]
                return

    def _op_set_tier(self, op: dict) -> None:
        assert self.structure is not None
        name = op.get("location_name", "")
        tier = op.get("tier", "")
        if name and tier and tier in {t.value for t in LocationTier}:
            self.structure.location_tiers[name] = tier

    def _op_set_icon(self, op: dict) -> None:
        assert self.structure is not None
        name = op.get("location_name", "")
        icon = op.get("icon", "")
        if name and icon and icon in {i.value for i in LocationIcon}:
            self.structure.location_icons[name] = icon

    def _op_set_parent(self, op: dict) -> None:
        assert self.structure is not None
        loc_name = op.get("location_name", "")
        parent_name = op.get("parent", "")
        if loc_name and parent_name and ("location_parent", loc_name) not in self._overridden_keys:
            self.structure.location_parents[loc_name] = parent_name
