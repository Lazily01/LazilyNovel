"""Actual visits require chapter-local location observations, not mentions."""
from __future__ import annotations


def current_locations(character) -> list[str]:
    return list(dict.fromkeys(observation.location for observation in character.location_observations or []
                             if observation.narrative_frame == "current" and observation.evidence.strip()))
