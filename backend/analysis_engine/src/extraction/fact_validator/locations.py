from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.utils.location_names import is_homonym_prone
from src.models.chapter_fact import (
    CharacterFact,
    EventFact,
    SpatialRelationship,
    WorldDeclaration,
)
from ._data import _LOCATION_NAME_NORMALIZE, _NAME_MIN_LEN, _NAME_MIN_LEN_OTHER, _VALID_CONFIDENCE, _VALID_DISTANCE_CLASS, _VALID_SPATIAL_RELATION_TYPES
from ._functions import _clamp_name, _get_contains_rank, _infer_type_from_name, _is_generic_location
import logging
logger = logging.getLogger("src.extraction/fact_validator")
class LocationMixin:
    def _validate_locations(self, locs, characters=None):
        """Validate locations using morphological rules + hallucination detection.

        Uses _is_generic_location() for structural pattern matching (replaces
        hardcoded blocklists) and character-name + suffix detection for hallucinations.
        """
        # Pre-processing: split compound location names joined by conjunctions
        # E.g., "新房与西院" → "新房" + "西院" as separate entries
        expanded_locs = []
        for loc in locs:
            split_parts = None
            for conj in ("与", "和", "及"):
                if conj in loc.name:
                    idx = loc.name.index(conj)
                    left = loc.name[:idx].strip()
                    right = loc.name[idx + 1:].strip()
                    if len(left) >= 2 and len(right) >= 2:
                        split_parts = [left, right]
                        break
            if split_parts:
                logger.debug(
                    "Splitting compound location: '%s' → %s",
                    loc.name, split_parts,
                )
                for part in split_parts:
                    expanded_locs.append(loc.model_copy(update={"name": part}))
            else:
                expanded_locs.append(loc)
        locs = expanded_locs

        # Build character name set for hallucination detection
        char_names: set[str] = set()
        if characters:
            for ch in characters:
                char_names.add(ch.name)
                char_names.update(ch.new_aliases)

        # Common hallucinated suffix patterns (e.g., "贾政府邸", "韩立住所")
        _HALLUCINATED_SUFFIXES = ("府邸", "住所", "居所", "家中", "宅邸", "房间")

        valid = []
        seen_names: set[str] = set()
        for loc in locs:
            name = _clamp_name(loc.name)
            # Normalize known variant spellings
            name = _LOCATION_NAME_NORMALIZE.get(name, name)
            if len(name) < _NAME_MIN_LEN_OTHER:
                continue
            # Deduplicate locations
            if name in seen_names:
                continue
            seen_names.add(name)
            # Morphological validation (replaces blocklist approach)
            reason = _is_generic_location(name, self._genre)
            if reason:
                logger.debug("Dropping location '%s': %s", name, reason)
                continue
            # Drop hallucinated "character_name + suffix" locations
            if char_names:
                is_hallucinated = False
                for suffix in _HALLUCINATED_SUFFIXES:
                    if name.endswith(suffix):
                        prefix = name[: -len(suffix)]
                        if prefix in char_names:
                            logger.debug(
                                "Dropping hallucinated location: %s (char=%s + suffix=%s)",
                                name, prefix, suffix,
                            )
                            is_hallucinated = True
                            break
                if is_hallucinated:
                    continue
            # Normalize parent field through the same pipeline (_clamp_name →
            # character variants → exact corrections). Without this, parent
            # strings like "南膳部洲" stay unnormalized and become phantom nodes.
            normalized_parent = loc.parent
            if normalized_parent:
                normalized_parent = _clamp_name(normalized_parent)
                normalized_parent = _LOCATION_NAME_NORMALIZE.get(
                    normalized_parent, normalized_parent
                )
            valid.append(
                loc.model_copy(update={"name": name, "parent": normalized_parent})
            )

        # Validate peers field
        cleaned_valid = []
        for loc in valid:
            if loc.peers:
                valid_peers = [
                    p for p in loc.peers
                    if p and p != loc.name and not _is_generic_location(p, self._genre)
                ]
                cleaned_valid.append(
                    loc.model_copy(update={"peers": valid_peers if valid_peers else None})
                )
            else:
                cleaned_valid.append(loc)

        return cleaned_valid

    def _validate_spatial_relationships(
        self, rels: list[SpatialRelationship], locations: list
    ) -> list[SpatialRelationship]:
        """Validate spatial relationships: check types, dedup, and ensure source/target exist."""
        loc_names = {loc.name for loc in locations}
        valid = []
        seen: set[tuple[str, str, str]] = set()
        for rel in rels:
            source = _clamp_name(rel.source)
            target = _clamp_name(rel.target)
            # Normalize known variant spellings
            source = _LOCATION_NAME_NORMALIZE.get(source, source)
            target = _LOCATION_NAME_NORMALIZE.get(target, target)
            if len(source) < _NAME_MIN_LEN or len(target) < _NAME_MIN_LEN:
                continue
            if source == target:
                continue
            relation_type = rel.relation_type
            if relation_type not in _VALID_SPATIAL_RELATION_TYPES:
                logger.debug(
                    "Dropping spatial rel with invalid type: %s", relation_type
                )
                continue
            # ── Contains direction fix: ensure source is larger than target ──
            if relation_type == "contains":
                swapped = False
                src_rank = _get_contains_rank(source)
                tgt_rank = _get_contains_rank(target)
                if src_rank is not None and tgt_rank is not None and src_rank > tgt_rank:
                    # Source is smaller (higher rank) than target → swap
                    source, target = target, source
                    swapped = True
                elif src_rank == tgt_rank or (src_rank is None and tgt_rank is None):
                    # Same rank or both unknown: use name length (longer = more specific = smaller)
                    if len(source) > len(target) + 2:
                        source, target = target, source
                        swapped = True
                    # Name containment tiebreak: "石圪节公社" starts with "石圪节"
                    elif source.startswith(target) and len(source) > len(target):
                        source, target = target, source
                        swapped = True
                if swapped:
                    logger.debug("Fixed contains inversion: %s→%s (was %s→%s)",
                                 source, target, target, source)

            confidence = rel.confidence if rel.confidence in _VALID_CONFIDENCE else "medium"
            # Deduplicate by (source, target, relation_type)
            key = (source, target, relation_type)
            if key in seen:
                continue
            seen.add(key)
            # Warn but don't drop if source/target not in extracted locations
            # (they may reference locations from other chapters)
            if source not in loc_names and target not in loc_names:
                logger.debug(
                    "Spatial rel %s->%s: neither in current chapter locations",
                    source, target,
                )
            evidence = rel.narrative_evidence[:50] if rel.narrative_evidence else ""
            # Validate distance_class enum
            distance_class = rel.distance_class
            if distance_class and distance_class not in _VALID_DISTANCE_CLASS:
                distance_class = None
            # Clamp confidence_score to 0.0-1.0
            confidence_score = rel.confidence_score
            if confidence_score is not None:
                confidence_score = max(0.0, min(1.0, confidence_score))
            valid.append(SpatialRelationship(
                source=source,
                target=target,
                relation_type=relation_type,
                value=rel.value,
                confidence=confidence,
                narrative_evidence=evidence,
                distance_class=distance_class,
                confidence_score=confidence_score,
                waypoints=rel.waypoints,
            ))
        return valid

    def _ensure_referenced_locations(
        self,
        locations: list,
        world_declarations: list[WorldDeclaration],
    ) -> list:
        """Auto-create LocationFact entries for parent refs and world_declaration names
        that don't already exist in the locations list.

        This fixes a common LLM extraction gap: the model references locations like
        东胜神洲 as a parent field or in region_division children, but doesn't create
        standalone location entries for them.
        """
        from src.models.chapter_fact import LocationFact

        existing_names = {loc.name for loc in locations}
        to_add: dict[str, LocationFact] = {}  # name -> LocationFact

        # 1. Collect parent references from existing locations (never resurrect filtered generic places like 村里/城里)
        genre = getattr(self, "_genre", None)
        for loc in locations:
            parent = loc.parent
            if parent:
                parent = _clamp_name(parent)
                parent = _LOCATION_NAME_NORMALIZE.get(parent, parent)
            if (
                parent
                and len(parent) >= _NAME_MIN_LEN_OTHER
                and parent not in existing_names
                and parent not in to_add
                and not _is_generic_location(parent, genre)
            ):
                to_add[parent] = LocationFact(
                    name=parent,
                    type=_infer_type_from_name(parent, genre=genre),
                    description="",
                )
                logger.debug("Auto-adding parent location: %s (referenced by %s)", parent, loc.name)

        # 2. Collect location names from world_declarations
        for decl in world_declarations:
            content = decl.content
            if decl.declaration_type == "region_division":
                # children are region names
                for child in content.get("children", []):
                    child = child.strip()
                    if (
                        child
                        and len(child) >= _NAME_MIN_LEN_OTHER
                        and child not in existing_names
                        and child not in to_add
                        and not _is_generic_location(child, genre)
                    ):
                        to_add[child] = LocationFact(
                            name=child,
                            type=_infer_type_from_name(child, genre=genre),
                            parent=content.get("parent"),
                            parent_evidence=decl.narrative_evidence or None,
                            description="",
                        )
                        logger.debug("Auto-adding location from region_division: %s", child)
                # parent of division
                div_parent = content.get("parent", "")
                if div_parent and div_parent.strip():
                    div_parent = div_parent.strip()
                    if (
                        len(div_parent) >= _NAME_MIN_LEN_OTHER
                        and div_parent not in existing_names
                        and div_parent not in to_add
                        and not _is_generic_location(div_parent, genre)
                    ):
                        to_add[div_parent] = LocationFact(
                            name=div_parent,
                            type=_infer_type_from_name(div_parent, genre=genre),
                            description="",
                        )
                        logger.debug("Auto-adding location from region_division parent: %s", div_parent)
            elif decl.declaration_type == "portal":
                # source_location and target_location
                for key in ("source_location", "target_location"):
                    loc_name = content.get(key, "")
                    if loc_name and loc_name.strip():
                        loc_name = loc_name.strip()
                        if (
                            len(loc_name) >= _NAME_MIN_LEN_OTHER
                            and loc_name not in existing_names
                            and loc_name not in to_add
                            and not _is_generic_location(loc_name, genre)
                        ):
                            to_add[loc_name] = LocationFact(
                                name=loc_name,
                                type="地点",
                                description="",
                            )
                            logger.debug("Auto-adding location from portal: %s", loc_name)

        if to_add:
            locations = locations + list(to_add.values())
            logger.info(
                "Auto-added %d referenced locations: %s",
                len(to_add),
                ", ".join(to_add.keys()),
            )
        return locations

    def _disambiguate_homonym_locations(
        self,
        locations: list,
        characters: list[CharacterFact],
        events: list[EventFact],
        spatial_relationships: list[SpatialRelationship],
    ) -> tuple[list, list[CharacterFact], list[EventFact], list[SpatialRelationship]]:
        """Disambiguate homonymous location names by adding parent prefix.

        Generic architectural names (夹道, 后门, etc.) that have a parent are
        renamed to "{parent}·{name}" (e.g. "大观园·夹道") to prevent data
        pollution when the same generic name exists in multiple buildings.

        Also updates all cross-references within the same ChapterFact.
        """
        rename_map: dict[str, str] = {}  # old_name -> new_name

        new_locations = []
        for loc in locations:
            if is_homonym_prone(loc.name) and loc.parent:
                new_name = f"{loc.parent}·{loc.name}"
                rename_map[loc.name] = new_name
                new_locations.append(loc.model_copy(update={"name": new_name}))
                logger.debug("Disambiguated location: '%s' → '%s'", loc.name, new_name)
            else:
                new_locations.append(loc)

        if not rename_map:
            return locations, characters, events, spatial_relationships

        logger.info(
            "Disambiguated %d homonym locations: %s",
            len(rename_map),
            ", ".join(f"{k}→{v}" for k, v in rename_map.items()),
        )

        # Sync references: characters[].locations_in_chapter
        new_characters = []
        for ch in characters:
            new_locs = [rename_map.get(loc, loc) for loc in ch.locations_in_chapter]
            observations = None if ch.location_observations is None else [
                observation.model_copy(update={"location": rename_map.get(observation.location, observation.location)})
                for observation in ch.location_observations]
            if new_locs != list(ch.locations_in_chapter) or observations != ch.location_observations:
                new_characters.append(ch.model_copy(update={"locations_in_chapter": new_locs,
                                                            "location_observations": observations}))
            else:
                new_characters.append(ch)

        # Sync references: events[].location
        new_events = []
        for ev in events:
            if ev.location and ev.location in rename_map:
                new_events.append(ev.model_copy(update={"location": rename_map[ev.location]}))
            else:
                new_events.append(ev)

        # Sync references: spatial_relationships[].source and .target
        new_spatial = []
        for rel in spatial_relationships:
            updates: dict = {}
            if rel.source in rename_map:
                updates["source"] = rename_map[rel.source]
            if rel.target in rename_map:
                updates["target"] = rename_map[rel.target]
            new_spatial.append(rel.model_copy(update=updates) if updates else rel)

        # Sync references: locations[].parent (rare: parent itself was disambiguated)
        final_locations = []
        for loc in new_locations:
            if loc.parent and loc.parent in rename_map:
                final_locations.append(loc.model_copy(update={"parent": rename_map[loc.parent]}))
            else:
                final_locations.append(loc)

        return final_locations, new_characters, new_events, new_spatial
