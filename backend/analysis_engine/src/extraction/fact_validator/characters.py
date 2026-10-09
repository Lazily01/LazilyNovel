from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.chapter_fact import (
    CharacterFact,
)
from ._data import _GENERIC_PERSON_CANDIDATES, _NAME_MIN_LEN
from ._functions import _clamp_name, _is_generic_person
import logging
from src.extraction.diagnostics import record
from src.extraction.affect import merge_observations
logger = logging.getLogger("src.extraction/fact_validator")
class CharacterMixin:
    def _validate_characters(
        self, chars: list[CharacterFact], *, distinct_pairs: set[frozenset] | None = None,
    ) -> list[CharacterFact]:
        """Remove empty names, deduplicate by name, clamp name length."""
        seen: dict[str, CharacterFact] = {}
        known_names = {_clamp_name(ch.name) for ch in chars}
        known_names.update(alias for ch in chars for alias in ch.new_aliases)
        for ch in chars:
            name = _clamp_name(ch.name)
            # Apply name corrections (e.g., 愣子 → 二愣子)
            if name in self._name_corrections:
                corrected = self._name_corrections[name]
                logger.debug(
                    "Name correction: '%s' → '%s'", name, corrected,
                )
                name = corrected
            if len(name) < _NAME_MIN_LEN:
                record("validator.character_removed", name=ch.name, reason="name_too_short")
                continue
            # Drop generic person references and pure titles
            # Exception: _GENERIC_PERSON_CANDIDATES are kept for later disambiguation
            # (e.g., "樵夫" → "灵台方寸山·樵夫" in validate() post-processing)
            if name not in _GENERIC_PERSON_CANDIDATES:
                reason = _is_generic_person(name, self._genre, known_names=known_names)
                if reason:
                    record("validator.character_removed", name=ch.name, reason=reason)
                    logger.debug("Dropping person '%s': %s", name, reason)
                    continue
            if name in seen:
                # Merge: combine aliases and locations
                existing = seen[name]
                merged_aliases = list(
                    dict.fromkeys(existing.new_aliases + ch.new_aliases)
                )
                merged_locations = list(
                    dict.fromkeys(
                        existing.locations_in_chapter + ch.locations_in_chapter
                    )
                )
                merged_abilities = existing.abilities_gained + ch.abilities_gained
                state = ch if ch.appearance and (
                    ch.appearance_frame == "current" or existing.appearance_frame != "current"
                ) else existing
                seen[name] = state.model_copy(update={
                    "name": name, "new_aliases": merged_aliases,
                    "abilities_gained": merged_abilities, "locations_in_chapter": merged_locations,
                    **merge_observations(existing, ch),
                    "location_observations": (None if existing.location_observations is None and ch.location_observations is None
                                               else [*(existing.location_observations or []), *(ch.location_observations or [])]),
                })
            else:
                seen[name] = ch.model_copy(update={"name": name})

        # ── Alias-based character merge ──
        # When character A explicitly lists character B as an alias and B
        # exists as a separate character, merge B into A. This handles cases
        # like 韩立/二愣子 where the LLM identifies them as the same person
        # but also extracts both names as separate character entries.
        merge_targets: dict[str, str] = {}  # name_to_remove -> name_to_keep
        for name, ch in seen.items():
            for alias in ch.new_aliases:
                if alias in seen and alias != name:
                    if distinct_pairs and frozenset((name, alias)) in distinct_pairs:
                        record("validator.alias_conflict", name=name, alias=alias,
                               reason="sourced_relationship_between_distinct_people")
                        continue
                    if alias not in merge_targets and name not in merge_targets:
                        merge_targets[alias] = name

        for target, keeper in merge_targets.items():
            if target not in seen or keeper not in seen:
                continue
            target_ch = seen.pop(target)
            keeper_ch = seen[keeper]
            merged_aliases = list(dict.fromkeys(
                keeper_ch.new_aliases + target_ch.new_aliases + [target]
            ))
            merged_aliases = [a for a in merged_aliases if a != keeper]
            merged_locations = list(dict.fromkeys(
                keeper_ch.locations_in_chapter + target_ch.locations_in_chapter
            ))
            merged_abilities = keeper_ch.abilities_gained + target_ch.abilities_gained
            state = keeper_ch if keeper_ch.appearance and (
                keeper_ch.appearance_frame == "current" or target_ch.appearance_frame != "current"
            ) else target_ch
            seen[keeper] = state.model_copy(update={
                "name": keeper, "new_aliases": merged_aliases,
                "abilities_gained": merged_abilities, "locations_in_chapter": merged_locations,
                **merge_observations(keeper_ch, target_ch),
                "location_observations": (None if keeper_ch.location_observations is None and target_ch.location_observations is None
                                           else [*(keeper_ch.location_observations or []), *(target_ch.location_observations or [])]),
            })
            logger.debug(
                "Merged character '%s' into '%s' via explicit alias link",
                target, keeper,
            )

        # Second pass: clean new_aliases against the full character set
        # This catches LLM errors where one character's name is wrongly
        # listed as another character's alias (e.g., 李俊 in 李逵's aliases)
        all_names = set(seen.keys())
        for name, ch in seen.items():
            cleaned = self._clean_aliases(ch.new_aliases, name, all_names)
            if len(cleaned) != len(ch.new_aliases):
                seen[name] = ch.model_copy(update={"new_aliases": cleaned})

        return list(seen.values())

    def _clean_aliases(
        self,
        aliases: list[str],
        owner_name: str,
        all_char_names: set[str],
    ) -> list[str]:
        """Clean new_aliases by removing three classes of erroneous aliases.

        1. Alias is another independent character in this chapter
        2. Alias is too long (>6 chars) — likely a descriptive phrase
        3. Alias contains another character's full name (e.g., "水军头领李俊")
        """
        cleaned = []
        for alias in aliases:
            if not alias:
                continue
            # Rule 1: alias is itself an independent character in this chapter
            if alias in all_char_names and alias != owner_name:
                logger.debug(
                    "Alias conflict: '%s' is independent char, removing from %s",
                    alias, owner_name,
                )
                continue
            # Rule 2: alias too long — descriptive phrases, not names
            if len(alias) > 6:
                logger.debug(
                    "Alias too long (%d): '%s' for %s",
                    len(alias), alias, owner_name,
                )
                continue
            # Rule 3: alias contains another character's full name
            contaminated = False
            for other in all_char_names:
                if (
                    other != owner_name
                    and len(other) >= 2
                    and other in alias
                    and alias != other
                ):
                    logger.debug(
                        "Alias contains other char: '%s' contains '%s', removing from %s",
                        alias, other, owner_name,
                    )
                    contaminated = True
                    break
            if contaminated:
                continue
            cleaned.append(alias)
        return cleaned

    def _remove_locations_from_characters(
        self, characters: list[CharacterFact], locations: list
    ) -> list[CharacterFact]:
        """Remove entries from characters that are actually location names."""
        loc_names = {loc.name for loc in locations}
        if not loc_names:
            return characters
        cleaned = []
        for ch in characters:
            if ch.name in loc_names:
                logger.debug(
                    "Removing location '%s' from characters list", ch.name
                )
                continue
            cleaned.append(ch)
        return cleaned

    # Suffixes that indicate a name match is part of a place/org, not a person
    _NAME_BOUNDARY_BLOCKLIST = set("国省市县镇村区域界地洲岛山河湖海洋城池寺庙观殿阁楼台塔")

    def _build_generic_person_rename_map(
        self,
        characters: list[CharacterFact],
        locations: list,
    ) -> dict[str, str]:
        """Build rename map for generic person disambiguation.

        Returns {old_name: new_name} for generic persons found in this chapter.
        E.g., {"樵夫": "灵台方寸山·樵夫"}
        """
        # Find primary setting location
        primary_setting: str | None = None
        for loc in locations:
            if getattr(loc, "role", None) == "setting" and loc.name:
                primary_setting = loc.name
                break
        if not primary_setting:
            for loc in locations:
                if loc.parent and loc.name:
                    primary_setting = loc.name
                    break
        if not primary_setting and locations:
            primary_setting = locations[0].name if locations[0].name else None

        if not primary_setting:
            return {}

        rename_map: dict[str, str] = {}
        for char in characters:
            if char.name in _GENERIC_PERSON_CANDIDATES:
                rename_map[char.name] = f"{primary_setting}·{char.name}"

        if rename_map:
            logger.info(
                "Disambiguated %d generic persons: %s",
                len(rename_map),
                ", ".join(f"{k}→{v}" for k, v in rename_map.items()),
            )

        return rename_map
