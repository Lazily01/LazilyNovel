"""Lightweight post-validation and cleaning for ChapterFact.

Location filtering uses a 3-layer approach based on Chinese place name morphology
(专名 + 通名 structure). See _bmad-output/spatial-entity-quality-research.md.
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._data import _BUDDHIST_CONCEPTS, _CHAR_VARIANTS, _CONCEPTUAL_GEO_WORDS, _CONTAINS_RANK_ORDER, _CONTAINS_SUFFIX_RANK, _DESCRIPTIVE_SUFFIXES, _DIRECTIONAL_RELATIVE_PHRASES, _EXACT_NAME_CORRECTIONS, _FALLBACK_GEO_BLOCKLIST, _FANTASY_LOCATION_WHITELIST, _FANTASY_PERSON_WHITELIST, _FURNITURE_OBJECT_NAMES, _GENERIC_FACILITY_NAMES, _GENERIC_MODIFIERS, _GENERIC_PERSON_CANDIDATES, _GENERIC_PERSON_WORDS, _GEO_GENERIC_SUFFIXES, _HISTORICAL_GENERIC_FACILITIES, _LOCATION_NAME_NORMALIZE, _NAME_MAX_LEN, _NAME_MIN_LEN, _NAME_MIN_LEN_OTHER, _PERSON_TITLE_SUFFIXES, _POSITIONAL_SUFFIXES, _PURE_TITLE_WORDS, _REALISTIC_GENERIC_FACILITIES, _REALISTIC_TITLE_ADDITIONS, _SUFFIX_TO_TYPE, _VALID_CONFIDENCE, _VALID_DISTANCE_CLASS, _VALID_EVENT_TYPES, _VALID_IMPORTANCE, _VALID_ITEM_ACTIONS, _VALID_ORG_ACTIONS, _VALID_SPATIAL_RELATION_TYPES, _VEHICLE_WORDS
from ._functions import _clamp_name, _get_contains_rank, _infer_type_from_name, _is_generic_location, _is_generic_person, _normalize_char_variants, get_name_variant_hint
from .validator import FactValidator
