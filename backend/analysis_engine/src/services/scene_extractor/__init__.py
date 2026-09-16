"""Scene extractor — split chapters into scenes for screenplay mode.

Uses a multi-signal scoring system to detect scene boundaries in Chinese
narrative text. No LLM needed — purely rule-based splitting.

Boundary signals and weights:
  - Narrator transition (却说/话说/且说/再说/单说)     5
  - Scene closure (不在话下/按下不表/暂且不提)          4
  - Time jump (次日/三日后/是夜/翌晨/过了数日)         4
  - Scene opening (但见/只见/来到/行至/进入)            3
  - Blank-line gap (2+ consecutive blank lines)       3
  - Dialogue cluster boundary (≥3 lines mode switch)  2
  - Location change (from ChapterFact events)         2
  - Participant change (from ChapterFact events)      1
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._patterns import _CHAPTER_ENDING, _DIALOGUE_STARTERS, _INTERNAL_TIME_JUMP, _NARRATOR_TRANSITION, _SCENE_CLOSURE, _SCENE_OPENING, _TIME_EVENING, _TIME_JUMP, _TIME_MORNING, _TIME_NIGHT, _TIME_NOON, _TIME_WEAK, _TONE_BATTLE, _TONE_HAPPY, _TONE_SAD, _TONE_TENSE, _scene_cache
from .api import _count_dialogue, _is_dialogue, extract_all_scenes, extract_scenes, extract_scenes_llm, get_chapter_scenes, invalidate_scene_cache
from .scene_builder import _build_rich_scene, _classify_character_roles, _classify_event_type, _detect_emotional_tone, _detect_time_of_day, _extract_heading, _extract_key_dialogue, _get_events_in_range
from .segmentation import _build_scenes_from_breaks, _compute_boundary_scores, _find_break_points, _map_events_to_paragraphs, _split_into_scenes
