from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from ._patterns import _CHAPTER_ENDING, _INTERNAL_TIME_JUMP, _NARRATOR_TRANSITION, _SCENE_CLOSURE, _SCENE_OPENING, _TIME_JUMP, _TIME_WEAK, _count_dialogue, _is_dialogue
from .scene_builder import _build_rich_scene
def _split_into_scenes(
    content: str,
    chapter_title: str,
    chapter_num: int,
    fact_data: dict | None,
) -> list[dict]:
    """Split chapter text into scenes using multi-signal boundary scoring."""
    # Split content preserving blank lines for gap detection
    raw_lines = content.split("\n")

    # Build paragraph list with original line indices (for blank-line gap detection)
    paragraphs: list[str] = []
    para_line_indices: list[int] = []  # maps para index -> original line index
    for i, line in enumerate(raw_lines):
        stripped = line.strip()
        if stripped:
            paragraphs.append(stripped)
            para_line_indices.append(i)

    if not paragraphs:
        return []

    # Collect fact data
    events = fact_data.get("events", []) if fact_data else []
    characters = fact_data.get("characters", []) if fact_data else []
    locations = fact_data.get("locations", []) if fact_data else []

    char_names = set()
    for ch in characters:
        char_names.add(ch.get("name", ""))
        char_names.update(ch.get("new_aliases", []))
    char_names.discard("")

    loc_names = [loc.get("name", "") for loc in locations if loc.get("name")]

    # Build event-to-paragraph mapping for location/participant signals
    event_locations = _map_events_to_paragraphs(events, paragraphs)

    # Compute boundary scores for each paragraph
    boundary_scores = _compute_boundary_scores(
        paragraphs, para_line_indices, raw_lines, event_locations
    )

    # Determine threshold — adaptive based on chapter length
    # Longer chapters need lower thresholds to get enough scene breaks
    if len(paragraphs) > 50:
        base_threshold = 3
    elif len(paragraphs) > 20:
        base_threshold = 4
    elif len(paragraphs) > 12:
        base_threshold = 5
    else:
        base_threshold = 6

    # Find scene break points
    break_points = _find_break_points(boundary_scores, base_threshold, min_scene_paras=3)

    # Build scenes from break points
    scenes = _build_scenes_from_breaks(
        paragraphs, break_points, chapter_num, char_names, loc_names, events
    )

    # Fallback: if still only 1 scene, try progressively lower thresholds
    if len(scenes) <= 1 and len(paragraphs) > 8:
        for drop in (1, 2):
            lower_threshold = max(base_threshold - drop, 3)
            if lower_threshold >= base_threshold:
                continue
            lower_breaks = _find_break_points(boundary_scores, lower_threshold, min_scene_paras=3)
            if len(lower_breaks) > len(break_points):
                scenes = _build_scenes_from_breaks(
                    paragraphs, lower_breaks, chapter_num, char_names, loc_names, events
                )
                break

    # Merge trivial trailing scenes (chapter ending phrases like "且听下回分解")
    if len(scenes) > 1:
        last = scenes[-1]
        pr = last.get("paragraph_range", [0, 0])
        last_para_count = pr[1] - pr[0] + 1
        if last_para_count <= 2:
            # Check if last scene is just closing text
            last_text = "\n".join(paragraphs[pr[0]:pr[1] + 1])
            if _CHAPTER_ENDING.search(last_text) or last_para_count == 1:
                # Merge into previous scene
                prev = scenes[-2]
                prev_pr = prev.get("paragraph_range", [0, 0])
                prev["paragraph_range"] = [prev_pr[0], pr[1]]
                # Update dialogue count
                extra_paras = paragraphs[prev_pr[1] + 1:pr[1] + 1]
                prev["dialogue_count"] = prev.get("dialogue_count", 0) + _count_dialogue(extra_paras)
                scenes.pop()

    return scenes


def _compute_boundary_scores(
    paragraphs: list[str],
    para_line_indices: list[int],
    raw_lines: list[str],
    event_locations: list[tuple[str, set[str]]],
) -> list[float]:
    """Compute a boundary score for each paragraph. Higher = stronger break signal."""
    n = len(paragraphs)
    scores = [0.0] * n

    # Track dialogue mode for cluster boundary detection
    is_dialogue_list = [_is_dialogue(p) for p in paragraphs]

    for i in range(n):
        para = paragraphs[i]
        score = 0.0

        # Signal 1: Narrator transition (weight 5)
        if _NARRATOR_TRANSITION.search(para):
            score += 5

        # Signal 2: Previous paragraph has scene closure (weight 4)
        if i > 0 and _SCENE_CLOSURE.search(paragraphs[i - 1]):
            score += 4

        # Signal 3: Time jump (weight 4)
        if _TIME_JUMP.search(para):
            score += 4

        # Signal 4: Scene opening phrase (weight 3)
        if _SCENE_OPENING.search(para):
            score += 3

        # Signal 4b: Weak time signal at start (weight 2)
        if _TIME_WEAK.search(para):
            score += 2

        # Signal 4c: Internal time jump in first 50 chars (weight 3)
        # Only if the ^ time jump didn't already fire
        if not _TIME_JUMP.search(para) and _INTERNAL_TIME_JUMP.search(para[:60]):
            score += 3

        # Signal 5: Blank-line gap (weight 3) — 2+ blank lines before this paragraph
        if i > 0:
            current_line_idx = para_line_indices[i]
            prev_line_idx = para_line_indices[i - 1]
            blank_count = current_line_idx - prev_line_idx - 1
            if blank_count >= 2:
                score += 3

        # Signal 6: Dialogue cluster boundary (weight 2)
        # Transition from ≥3 consecutive dialogue to ≥3 consecutive narration (or vice versa)
        if i >= 3:
            # Check if previous 3 paras were all dialogue and current starts narration streak
            prev_dialogue = all(is_dialogue_list[i - j] for j in range(1, 4))
            if prev_dialogue and not is_dialogue_list[i]:
                # Check forward: at least 2 more narration lines
                fwd_narration = sum(
                    1 for j in range(i, min(i + 3, n)) if not is_dialogue_list[j]
                )
                if fwd_narration >= 2:
                    score += 2

            prev_narration = all(not is_dialogue_list[i - j] for j in range(1, 4))
            if prev_narration and is_dialogue_list[i]:
                fwd_dialogue = sum(
                    1 for j in range(i, min(i + 3, n)) if is_dialogue_list[j]
                )
                if fwd_dialogue >= 2:
                    score += 2

        # Signal 7 & 8: Location and participant changes from events (weight 2 + 1)
        if event_locations and i < len(event_locations):
            cur_loc, cur_parts = event_locations[i]
            if i > 0:
                prev_loc, prev_parts = event_locations[i - 1]
                if cur_loc and prev_loc and cur_loc != prev_loc:
                    score += 2  # Location change
                if cur_parts and prev_parts:
                    overlap = len(cur_parts & prev_parts)
                    total = len(cur_parts | prev_parts)
                    if total > 0 and overlap / total < 0.4:
                        score += 1  # Significant participant change

        scores[i] = score

    return scores


def _map_events_to_paragraphs(
    events: list[dict],
    paragraphs: list[str],
) -> list[tuple[str, set[str]]]:
    """Map each paragraph to the nearest event's location and participants.

    Returns a list parallel to paragraphs: (location, participant_set).
    """
    if not events:
        return []

    # For each event, find which paragraph it best matches (by keyword overlap)
    event_para_map: list[tuple[int, dict]] = []
    for evt in events:
        summary = evt.get("summary", "")
        participants = evt.get("participants", [])
        # Find best matching paragraph
        best_idx = 0
        best_score = 0
        keywords = set(summary) | set("".join(participants))
        for i, p in enumerate(paragraphs):
            overlap = len(keywords & set(p))
            if overlap > best_score:
                best_score = overlap
                best_idx = i
        event_para_map.append((best_idx, evt))

    # Sort by paragraph index
    event_para_map.sort(key=lambda x: x[0])

    # Build per-paragraph location/participant info (propagate from nearest event)
    result: list[tuple[str, set[str]]] = [("", set()) for _ in paragraphs]
    cur_loc = ""
    cur_parts: set[str] = set()

    evt_idx = 0
    for i in range(len(paragraphs)):
        while evt_idx < len(event_para_map) and event_para_map[evt_idx][0] <= i:
            evt = event_para_map[evt_idx][1]
            loc = evt.get("location") or ""
            if loc:
                cur_loc = loc
            parts = set(evt.get("participants", []))
            if parts:
                cur_parts = parts
            evt_idx += 1
        result[i] = (cur_loc, set(cur_parts))

    return result


def _find_break_points(
    scores: list[float],
    threshold: float,
    min_scene_paras: int = 3,
) -> list[int]:
    """Find paragraph indices where scene breaks should occur.

    A break at index i means a new scene starts at paragraph i.
    Always includes 0 (the first paragraph starts the first scene).

    For very strong boundaries (score >= 7, e.g. narrator transitions like 却说),
    the minimum scene distance is relaxed to 2 paragraphs, since a short scene
    between two strong transitions is a valid narrative unit.
    """
    breaks = [0]

    for i in range(1, len(scores)):
        if scores[i] >= threshold:
            # Strong boundaries allow shorter preceding scenes
            min_dist = 2 if scores[i] >= 7 else min_scene_paras
            if i - breaks[-1] >= min_dist:
                breaks.append(i)

    return breaks


def _build_scenes_from_breaks(
    paragraphs: list[str],
    break_points: list[int],
    chapter_num: int,
    char_names: set[str],
    loc_names: list[str],
    events: list[dict],
) -> list[dict]:
    """Build scene dicts from break point indices."""
    scenes = []

    for idx, start in enumerate(break_points):
        end = break_points[idx + 1] if idx + 1 < len(break_points) else len(paragraphs)
        scene_paras = paragraphs[start:end]

        scene = _build_rich_scene(
            index=idx,
            chapter_num=chapter_num,
            paragraphs=scene_paras,
            paragraph_range=[start, end - 1],
            char_names=char_names,
            loc_names=loc_names,
            events=events,
            all_paragraphs=paragraphs,
        )
        scenes.append(scene)

    return scenes


# ── Rich scene metadata builders ─────────────────
