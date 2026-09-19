"""空间尺度与层级检测(由原 world_structure_agent.py 拆分,行为不变)。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._context import *  # noqa: F401,F403

class SpatialLayersMixin:
    def _detect_spatial_scale(self) -> str:
        """Infer spatial scale from highest tier + location count + genre + distance cross-validation.

        Enhanced 9-level detection:
        - room/building/district/city/national/continental/planetary/cosmic/interstellar
        - Backward compatible: preserves existing spatial_scale if already set with user overrides
        """
        assert self.structure is not None
        genre = (self.structure.novel_genre_hint or "").lower()
        tier_counts = Counter(self.structure.location_tiers.values())
        total_locs = sum(tier_counts.values())

        # Find highest (most macro) tier present
        _TIER_SCALE_MAP: dict[str, str] = {
            "world": "cosmic",
            "continent": "continental",
            "kingdom": "national",
            "region": "national",
            "city": "city",
            "site": "district",
            "building": "building",
        }
        highest_tier = "building"
        _TIER_ORDER = ["world", "continent", "kingdom", "region", "city", "site", "building"]
        for t in _TIER_ORDER:
            if tier_counts.get(t, 0) > 0:
                highest_tier = t
                break

        base_scale = _TIER_SCALE_MAP.get(highest_tier, "continental")

        # Check for multi-layer (celestial / underworld / spirit)
        non_overworld = [l for l in self.structure.layers if l.layer_id != "overworld"]
        has_sky = any(l.layer_type == LayerType.sky for l in non_overworld)

        # Promote to cosmic if multi-realm
        if has_sky and base_scale in ("continental", "national"):
            base_scale = "cosmic"

        # Genre-based constraints (ceiling)
        _GENRE_CEILING: dict[str, str] = {
            "urban": "city",
            "campus": "district",
            "mystery": "city",
            "romance": "city",
        }
        ceiling = _GENRE_CEILING.get(genre)
        if ceiling:
            _SCALE_ORDER = [
                "room", "building", "district", "city", "national",
                "continental", "planetary", "cosmic", "interstellar",
            ]
            if ceiling in _SCALE_ORDER and base_scale in _SCALE_ORDER:
                if _SCALE_ORDER.index(base_scale) > _SCALE_ORDER.index(ceiling):
                    base_scale = ceiling

        # Genre-based floor (applied BEFORE location count correction)
        # so count correction has final say on preventing oversized canvas
        if genre in ("wuxia", "historical", "realistic") and base_scale in ("room", "building", "district", "city"):
            base_scale = "national"
        # fantasy floor 只到 continental：cosmic 必须由真实太空/星际地点证据
        # 触发（此前任何奇幻小说一律 cosmic → 8000×4500 画布比例失调）
        if genre == "fantasy" and base_scale in ("room", "building", "district", "city", "national"):
            base_scale = "continental"

        # Location count correction: very few locations → force smaller scale
        # (overrides genre floor to prevent huge canvas for tiny datasets)
        if total_locs <= 5 and base_scale not in ("room", "building"):
            base_scale = "building"
        elif total_locs <= 15 and base_scale not in ("room", "building", "district"):
            base_scale = "district"
        elif total_locs <= 20 and base_scale in ("continental", "planetary", "cosmic", "interstellar"):
            base_scale = "city"

        return base_scale

    @staticmethod
    def _detect_layer_scale(location_count: int) -> str:
        """Detect spatial scale for non-overworld layers based on location count."""
        if location_count <= 5:
            return "building"
        if location_count <= 15:
            return "district"
        if location_count <= 50:
            return "city"
        if location_count <= 150:
            return "national"
        return "continental"

    def _detect_layer(self, name: str, loc_type: str) -> str | None:
        """Return layer_id if the location matches celestial/underworld/underwater/realm keywords."""
        for kw in _CELESTIAL_KEYWORDS:
            if kw in name:
                return "celestial"
        for kw in _CELESTIAL_EXACT:
            if name == kw:  # exact match only — avoids "后天宫" matching "天宫"
                return "celestial"
        for kw in _UNDERWORLD_KEYWORDS:
            if kw in name:
                return "underworld"
        for kw in _UNDERWATER_KEYWORDS:
            if kw in name:
                return "underwater"
        # Skip excluded names before realm matching (e.g., "修仙界" ≠ "仙界")
        if any(ex in name for ex in _REALM_LAYER_EXCLUDE):
            return None
        # Realm detection — match longest keyword first to prefer
        # "真仙界" over "仙界", "三体游戏世界" over "三体世界"
        # Sci-fi realm keywords (太阳系/银河系/三体*) are skipped for
        # historical/wuxia/fantasy genres to avoid false matches.
        _SCIFI_LAYER_IDS = {"solarsystem", "galaxy", "trisolaris", "trisolaris-game"}
        genre = self.structure.novel_genre_hint if self.structure else ""
        skip_scifi = genre in ("historical", "wuxia", "fantasy")
        best_kw = ""
        best_layer = None
        for kw, (layer_id, _) in _REALM_LAYER_KEYWORDS.items():
            if skip_scifi and layer_id in _SCIFI_LAYER_IDS:
                continue
            if kw in name and len(kw) > len(best_kw):
                best_kw = kw
                best_layer = layer_id
        if best_layer:
            return best_layer

        # Sci-fi fallback: assign to cosmic layers by keyword.
        # Only apply for urban/realistic/unknown genres — historical/wuxia/fantasy
        # novels have "太阳阵", "火星阵" etc. that are NOT astronomy.
        genre = self.structure.novel_genre_hint if self.structure else ""
        if genre not in ("historical", "wuxia", "fantasy"):
            for keywords, layer_id in _SCIFI_LAYER_RULES:
                if any(kw in name for kw in keywords):
                    return layer_id

        return None

    def _ensure_layer_exists(self, layer_id: str) -> None:
        """Create a layer if it doesn't already exist."""
        assert self.structure is not None
        if self._has_layer(layer_id):
            return

        # Static mapping for well-known layers
        type_map: dict[str, tuple[LayerType, str]] = {
            "celestial": (LayerType.sky, "天界"),
            "underworld": (LayerType.underground, "冥界/地府"),
            "underwater": (LayerType.underwater, "海底/龙宫"),
            # Sci-fi layers — pocket dimensions (separate spatial spaces)
            "solarsystem": (LayerType.pocket, "太阳系"),
            "galaxy": (LayerType.pocket, "银河系"),
            "trisolaris": (LayerType.pocket, "三体世界"),
            "trisolaris-game": (LayerType.pocket, "三体游戏"),
        }
        # Add realm layers from _REALM_LAYER_KEYWORDS
        for kw, (lid, display_name) in _REALM_LAYER_KEYWORDS.items():
            if lid not in type_map:
                type_map[lid] = (LayerType.overworld, display_name)

        layer_type, layer_name = type_map.get(
            layer_id, (LayerType.pocket, layer_id)
        )
        self.structure.layers.append(MapLayer(
            layer_id=layer_id,
            name=layer_name,
            layer_type=layer_type,
            description=f"自动创建: {layer_name}",
        ))
        logger.info("Auto-created layer: %s (%s)", layer_id, layer_name)

    def _has_layer(self, layer_id: str) -> bool:
        assert self.structure is not None
        return any(l.layer_id == layer_id for l in self.structure.layers)

    def _assign_region(
        self, name: str, loc_type: str, parent: str | None,
    ) -> None:
        """Assign a location to a region based on parent or name heuristics."""
        assert self.structure is not None

        # If parent is a known region, assign to it
        if parent:
            for layer in self.structure.layers:
                for region in layer.regions:
                    if region.name == parent:
                        self.structure.location_region_map[name] = parent
                        return

        # If it's a macro type, create/find a region and infer direction
        if any(suffix in loc_type for suffix in _MACRO_GEO_SUFFIXES):
            direction = self._infer_direction(name, loc_type)
            # Check if region already exists
            overworld = self._get_layer("overworld")
            if overworld is not None:
                existing = [r for r in overworld.regions if r.name == name]
                if not existing:
                    overworld.regions.append(WorldRegion(
                        name=name,
                        cardinal_direction=direction,
                        region_type=loc_type,
                    ))
            # Region maps to itself
            self.structure.location_region_map[name] = name
            return

        # If parent is set but not a known region, still record the mapping
        if parent and parent in self.structure.location_region_map:
            parent_region = self.structure.location_region_map[parent]
            self.structure.location_region_map[name] = parent_region

    def _infer_direction(self, name: str, loc_type: str = "") -> str | None:
        """Infer cardinal direction from location name using hint service."""
        return extract_direction_hint(name, loc_type)

    def _get_layer(self, layer_id: str) -> MapLayer | None:
        assert self.structure is not None
        for layer in self.structure.layers:
            if layer.layer_id == layer_id:
                return layer
        return None
