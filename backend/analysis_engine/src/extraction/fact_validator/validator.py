from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.chapter_fact import (
    ChapterFact,
)

from .characters import CharacterMixin
from .events import EventMixin
from .locations import LocationMixin
from .relationships import RelationshipMixin


class FactValidator(CharacterMixin, RelationshipMixin, LocationMixin, EventMixin):
    """Validate and clean a ChapterFact instance."""

    def __init__(self, genre: str | None = None, *, skip_validation: bool = False) -> None:
        self._genre = genre
        self._skip_validation = skip_validation  # For ablation experiments
        # name_corrections: short_name → full_name mapping built from
        # entity dictionary.  E.g., {"愣子": "二愣子"} when the dictionary
        # contains "二愣子" with a numeric prefix that jieba/LLM truncated.
        self._name_corrections: dict[str, str] = {}

    def set_name_corrections(self, corrections: dict[str, str]) -> None:
        """Set name correction mapping (truncated_name → full_name).

        Built from entity dictionary by AnalysisService at startup.
        Applied during character validation to fix LLM extraction errors
        where numeric-prefix names are truncated (e.g., 愣子 → 二愣子).
        """
        self._name_corrections = corrections

    def validate(self, fact: ChapterFact) -> ChapterFact:
        """Return a cleaned copy of the ChapterFact."""
        if self._skip_validation:
            return fact  # Ablation: bypass all validation
        characters = self._validate_characters(fact.characters)
        relationships = self._validate_relationships(fact.relationships, characters)
        locations = self._validate_locations(fact.locations, characters)
        spatial_relationships = self._validate_spatial_relationships(
            fact.spatial_relationships, locations
        )
        item_events = self._validate_item_events(fact.item_events)
        org_events = self._validate_org_events(fact.org_events)
        events = self._validate_events(fact.events)
        new_concepts = self._validate_concepts(fact.new_concepts)
        world_declarations = self._validate_world_declarations(fact.world_declarations)

        # Post-processing: ensure referenced parent locations exist as entries
        locations = self._ensure_referenced_locations(locations, world_declarations)

        # Post-processing: remove location names incorrectly placed in characters
        characters = self._remove_locations_from_characters(characters, locations)

        # Post-processing: fill empty event participants/locations from summaries
        events = self._fill_event_participants(characters, events)
        events = self._fill_event_locations(locations, events)

        # Cross-check: ensure event participants exist in characters
        characters = self._ensure_participants_in_characters(characters, events)

        # Cross-check: ensure relationship persons exist in characters
        characters = self._ensure_relation_persons_in_characters(
            characters, relationships
        )

        # Post-processing: disambiguate homonymous location names (N29.3)
        # Renames generic names like "夹道" → "大观园·夹道" when parent is known.
        # Must run after all other validation so parent fields are finalized.
        locations, characters, events, spatial_relationships = (
            self._disambiguate_homonym_locations(
                locations, characters, events, spatial_relationships,
            )
        )

        # Post-processing: disambiguate generic person names (v0.65)
        # Renames "樵夫" → "灵台方寸山·樵夫" using the chapter's primary setting.
        # Must run AFTER _validate_characters (which already ran) but we need
        # the rename_map to sync across relationships and events.
        person_rename_map = self._build_generic_person_rename_map(characters, locations)
        if person_rename_map:
            characters = [
                ch.model_copy(update={"name": person_rename_map[ch.name]})
                if ch.name in person_rename_map else ch
                for ch in characters
            ]
            relationships = [
                rel.model_copy(update={
                    **({"person_a": person_rename_map[rel.person_a]} if rel.person_a in person_rename_map else {}),
                    **({"person_b": person_rename_map[rel.person_b]} if rel.person_b in person_rename_map else {}),
                }) if rel.person_a in person_rename_map or rel.person_b in person_rename_map else rel
                for rel in relationships
            ]
            events = [
                evt.model_copy(update={"participants": [person_rename_map.get(p, p) for p in evt.participants]})
                if any(p in person_rename_map for p in evt.participants) else evt
                for evt in events
            ]

        present_characters = None
        if fact.present_characters is not None:
            valid_names = {ch.name for ch in characters}
            alias_to_name = {
                alias: ch.name for ch in characters for alias in ch.new_aliases
            }
            present_characters = list(dict.fromkeys(
                canonical for raw in fact.present_characters
                if isinstance(raw, str)
                for corrected in [self._name_corrections.get(raw.strip(), raw.strip())]
                for renamed in [person_rename_map.get(corrected, corrected)]
                for canonical in [alias_to_name.get(renamed, renamed)]
                if canonical in valid_names
            ))

        return ChapterFact(
            chapter_id=fact.chapter_id,
            novel_id=fact.novel_id,
            characters=characters,
            present_characters=present_characters,
            relationships=relationships,
            locations=locations,
            spatial_relationships=spatial_relationships,
            item_events=item_events,
            org_events=org_events,
            events=events,
            new_concepts=new_concepts,
            foreshadowing=fact.foreshadowing,
            world_declarations=world_declarations,
        )
