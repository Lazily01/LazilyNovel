from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import re
from ._patterns import _TIME_EVENING, _TIME_MORNING, _TIME_NIGHT, _TIME_NOON, _TONE_BATTLE, _TONE_HAPPY, _TONE_SAD, _TONE_TENSE, _count_dialogue, _is_dialogue

def _get_events_in_range(
    events: list[dict],
    paragraph_range: list[int],
    all_paragraphs: list[str],
) -> list[dict]:
    """Get events that likely belong to this scene's paragraph range."""
    if not events:
        return []

    # Simple heuristic: match events by finding their summary text in scene paragraphs
    scene_text = "\n".join(all_paragraphs[paragraph_range[0]:paragraph_range[1] + 1])
    result = []
    for evt in events:
        summary = evt.get("summary", "")
        participants = evt.get("participants", [])
        # Check if any participant or key summary words appear in scene text
        if any(p in scene_text for p in participants if p):
            result.append({"summary": summary, "type": evt.get("type", "")})
        elif summary and any(kw in scene_text for kw in summary[:10]):
            result.append({"summary": summary, "type": evt.get("type", "")})

    return result[:5]  # Limit to 5 events per scene
def _build_rich_scene(
    index: int,
    chapter_num: int,
    paragraphs: list[str],
    paragraph_range: list[int],
    char_names: set[str],
    loc_names: list[str],
    events: list[dict],
    all_paragraphs: list[str],
) -> dict:
    """Build a scene dict with rich metadata."""
    text = "\n".join(paragraphs)

    # --- Characters present in this scene ---
    present_chars = [c for c in char_names if c in text]

    # --- Character roles (主/配/提及) ---
    character_roles = _classify_character_roles(paragraphs, present_chars)

    # --- Location ---
    scene_loc = ""
    for loc in loc_names:
        if loc in text:
            scene_loc = loc
            break

    # --- Heading (first non-dialogue sentence, truncated) ---
    heading = _extract_heading(paragraphs)

    # --- Title (from heading or fallback) ---
    title = heading if heading else f"场景 {index + 1}"

    # --- Time of day ---
    time_of_day = _detect_time_of_day(text)

    # --- Emotional tone ---
    emotional_tone = _detect_emotional_tone(text)

    # --- Key dialogue (1-2 most informative dialogue lines) ---
    key_dialogue = _extract_key_dialogue(paragraphs)

    # --- Event type ---
    event_type = _classify_event_type(paragraphs, events, paragraph_range, all_paragraphs)

    # --- Description (first paragraph, truncated) ---
    description = paragraphs[0][:100] if paragraphs else ""

    # --- Dialogue count ---
    dialogue_count = _count_dialogue(paragraphs)

    # --- Events in this scene range ---
    scene_events = _get_events_in_range(events, paragraph_range, all_paragraphs)

    return {
        "index": index,
        "chapter": chapter_num,
        "title": title,
        "location": scene_loc,
        "characters": [cr["name"] for cr in character_roles][:10],
        "description": description,
        "dialogue_count": dialogue_count,
        "paragraph_range": paragraph_range,
        "events": scene_events,
        # New rich metadata
        "heading": heading,
        "time_of_day": time_of_day,
        "emotional_tone": emotional_tone,
        "key_dialogue": key_dialogue,
        "character_roles": character_roles[:10],
        "event_type": event_type,
    }


def _extract_heading(paragraphs: list[str]) -> str:
    """Extract scene heading from first non-dialogue paragraph."""
    for p in paragraphs[:5]:
        if not _is_dialogue(p):
            # Take first sentence or first 20 chars
            # Split by Chinese punctuation
            for sep in ("。", "，", "；", "！", "？"):
                idx = p.find(sep)
                if 0 < idx <= 25:
                    return p[:idx]
            return p[:20]
    return ""


def _detect_time_of_day(text: str) -> str:
    """Detect time of day from text content."""
    # Check a limited prefix to avoid false matches deep in text
    check_text = text[:200]
    if _TIME_MORNING.search(check_text):
        return "早"
    if _TIME_NOON.search(check_text):
        return "午"
    if _TIME_EVENING.search(check_text):
        return "晚"
    if _TIME_NIGHT.search(check_text):
        return "夜"
    return ""


def _detect_emotional_tone(text: str) -> str:
    """Detect dominant emotional tone from text content."""
    counts: dict[str, int] = {
        "战斗": len(_TONE_BATTLE.findall(text)),
        "悲伤": len(_TONE_SAD.findall(text)),
        "欢乐": len(_TONE_HAPPY.findall(text)),
        "紧张": len(_TONE_TENSE.findall(text)),
    }
    max_tone = max(counts, key=counts.get)  # type: ignore[arg-type]
    if counts[max_tone] >= 3:
        return max_tone
    return "平静"


def _extract_key_dialogue(paragraphs: list[str]) -> list[str]:
    """Extract 1-2 most informative dialogue lines from paragraphs."""
    dialogues: list[str] = []
    for p in paragraphs:
        if _is_dialogue(p) and len(p) >= 8:
            dialogues.append(p)

    if not dialogues:
        return []

    # Sort by length (longer = more informative), take top 2
    dialogues.sort(key=len, reverse=True)
    result = []
    for d in dialogues[:2]:
        # Truncate very long dialogue
        if len(d) > 60:
            d = d[:57] + "..."
        result.append(d)
    return result


def _classify_character_roles(
    paragraphs: list[str],
    present_chars: list[str],
) -> list[dict]:
    """Classify characters as 主 (lead), 配 (supporting), or 提及 (mentioned).

    - 主: appears in ≥3 paragraphs OR has dialogue
    - 配: appears in ≥2 paragraphs
    - 提及: appears only once
    """
    if not present_chars:
        return []

    text = "\n".join(paragraphs)
    dialogue_text = "\n".join(p for p in paragraphs if _is_dialogue(p))

    char_scores: list[tuple[str, int, str]] = []  # (name, frequency, role)
    for name in present_chars:
        freq = text.count(name)
        in_dialogue = name in dialogue_text
        para_count = sum(1 for p in paragraphs if name in p)

        if para_count >= 3 or in_dialogue:
            role = "主"
        elif para_count >= 2:
            role = "配"
        else:
            role = "提及"

        char_scores.append((name, freq, role))

    # Sort: 主 first, then 配, then 提及; within each group by frequency desc
    role_order = {"主": 0, "配": 1, "提及": 2}
    char_scores.sort(key=lambda x: (role_order[x[2]], -x[1]))

    return [{"name": name, "role": role} for name, _, role in char_scores]


def _classify_event_type(
    paragraphs: list[str],
    events: list[dict],
    paragraph_range: list[int],
    all_paragraphs: list[str],
) -> str:
    """Classify the scene type: 对话/战斗/旅行/描写/回忆."""
    text = "\n".join(paragraphs)
    dialogue_ratio = _count_dialogue(paragraphs) / max(len(paragraphs), 1)

    # Check for battle keywords (stricter regex requires compound words)
    battle_score = len(_TONE_BATTLE.findall(text))
    if battle_score >= 3:
        return "战斗"

    # Check for travel keywords
    travel_pattern = re.compile(
        r"[行走赶奔飞骑]了|一路|赶路|启程|上路|动身|出发|前[行往进]|奔[向往]"
    )
    travel_score = len(travel_pattern.findall(text))
    if travel_score >= 3:
        return "旅行"

    # Check for flashback/memory keywords (require ≥2 matches to avoid false positives)
    # Note: 当日 excluded — it means "on that day" (neutral temporal), not a flashback
    memory_pattern = re.compile(
        r"想[起当到]|回忆|当[年初]|从前|往[日事昔]|昔[日年]|记得|犹记"
    )
    memory_score = len(memory_pattern.findall(text))
    if memory_score >= 2 and dialogue_ratio < 0.3:
        return "回忆"

    # High dialogue ratio
    if dialogue_ratio >= 0.5:
        return "对话"

    # Default to description
    return "描写"

