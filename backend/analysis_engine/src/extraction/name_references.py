"""Canonical person references across the typed chapter-fact fields."""
from __future__ import annotations


def apply_person_names(fact, mapping: dict[str, str]) -> None:
    for character in fact.characters:
        character.name = mapping.get(character.name, character.name)
        for attitude in character.attitudes or []:
            attitude.target = mapping.get(attitude.target, attitude.target)
    if fact.present_characters is not None:
        fact.present_characters = list(dict.fromkeys(mapping.get(name, name) for name in fact.present_characters))
    for relationship in fact.relationships:
        relationship.person_a = mapping.get(relationship.person_a, relationship.person_a)
        relationship.person_b = mapping.get(relationship.person_b, relationship.person_b)
    for event in fact.events:
        event.participants = list(dict.fromkeys(mapping.get(name, name) for name in event.participants))
        if event.actor:
            event.actor = mapping.get(event.actor, event.actor)
    for item in fact.item_events:
        if item.actor:
            item.actor = mapping.get(item.actor, item.actor)
        if item.recipient:
            item.recipient = mapping.get(item.recipient, item.recipient)
    for organization in fact.org_events:
        if organization.member:
            organization.member = mapping.get(organization.member, organization.member)
    for entry in (*fact.foreshadowing, *fact.new_concepts):
        entry.related = list(dict.fromkeys(mapping.get(name, name) for name in entry.related))
