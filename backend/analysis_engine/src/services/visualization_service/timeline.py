
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import defaultdict



logger = logging.getLogger(__name__)
from .graph import _load_facts_in_range

async def get_timeline_data(
    novel_id: str, chapter_start: int, chapter_end: int
) -> dict:
    # 图谱加载器会附带第 0 章规划种子；时间线只展示已写正文中发生的事。
    loaded_facts = await _load_facts_in_range(novel_id, chapter_start, chapter_end)
    facts = [fact for fact in loaded_facts if fact.chapter_id > 0]

    events: list[dict] = []
    swimlanes: dict[str, list[int]] = defaultdict(list)
    seen_characters: set[str] = set()

    event_id = 0

    def _add(summary: str, etype: str, importance: str,
             participants: list[str], location: str | None, ch: int,
             extra: dict | None = None) -> None:
        nonlocal event_id
        is_major = len(participants) >= _MAJOR_PARTICIPANT_THRESHOLD
        if is_major and importance == "medium":
            importance = "high"
        entry: dict = {
            "id": event_id,
            "chapter": ch,
            "summary": summary,
            "type": etype,
            "importance": importance,
            "participants": participants,
            "location": location,
            "is_major": is_major,
        }
        if extra:
            entry.update(extra)
        events.append(entry)
        for p in participants:
            swimlanes[p].append(event_id)
        event_id += 1

    # ── Pre-compute character chapter counts (for 登场 filtering) ──
    char_chapters: dict[str, set[int]] = defaultdict(set)
    for fact in facts:
        for char in fact.characters:
            char_chapters[char.name].add(fact.chapter_id)

    # ── Pre-compute relationship history for change detection ──
    prev_relations: dict[tuple[str, str], str] = {}  # (a, b) → last relation_type
    for fact in loaded_facts:
        if fact.chapter_id != 0:
            continue
        for rel in fact.relationships:
            key = (min(rel.person_a, rel.person_b), max(rel.person_a, rel.person_b))
            prev_relations[key] = rel.relation_type

    # ── Load scene data for emotional_tone linking ──
    from src.db import chapter_fact_store
    scene_tone_map: dict[int, list[dict]] = {}  # chapter → [{characters, tone}]
    try:
        all_scenes = await chapter_fact_store.get_all_scenes(novel_id)
        for scene in all_scenes:
            ch_id = scene.get("chapter", 0)
            if ch_id < chapter_start or ch_id > chapter_end:
                continue
            scene_tone_map.setdefault(ch_id, []).append({
                "characters": set(scene.get("characters", [])),
                "tone": scene.get("emotional_tone", ""),
                "location": scene.get("location", ""),
            })
    except Exception:
        pass  # scene data unavailable, continue without

    def _match_scene_tone(ch: int, participants: list[str]) -> str | None:
        """Find best-matching scene emotional_tone for an event."""
        scenes = scene_tone_map.get(ch)
        if not scenes:
            return None
        p_set = set(participants)
        best_overlap = 0
        best_tone = None
        for s in scenes:
            overlap = len(p_set & s["characters"])
            if overlap > best_overlap and s["tone"]:
                best_overlap = overlap
                best_tone = s["tone"]
        return best_tone

    for fact in facts:
        ch = fact.chapter_id

        # ── Original events (战斗/成长/社交/旅行/其他) ──
        for ev in fact.events:
            tone = _match_scene_tone(ch, ev.participants)
            _add(ev.summary, ev.type, ev.importance,
                 ev.participants, ev.location, ch,
                 {"actor": ev.actor, "evidence": ev.evidence, "narrative_frame": ev.narrative_frame,
                  **({"emotional_tone": tone} if tone else {})})

        # ── Derived: 角色登场 (character first appearance) ──
        # Only emit for characters appearing in ≥ N chapters (filters one-timers)
        for char in fact.characters:
            if char.name not in seen_characters:
                seen_characters.add(char.name)
                if len(char_chapters.get(char.name, set())) >= _MIN_APPEARANCE_CHAPTERS:
                    from src.extraction.character_locations import current_locations
                    places = current_locations(char)
                    loc = places[0] if places else None
                    _add(f"{char.name} 首次登场", "角色登场", "medium",
                         [char.name], loc, ch)

        # ── Derived: 物品交接 (item events) ──
        # Filter noise actions (出现/存在/提及)
        for ie in fact.item_events:
            if ie.action in _ITEM_NOISE_ACTIONS:
                continue
            participants = [ie.actor]
            if ie.recipient:
                participants.append(ie.recipient)
            summary = f"{ie.actor} {ie.action} {ie.item_name}"
            if ie.recipient:
                summary += f" → {ie.recipient}"
            _add(summary, "物品交接", "medium", participants, None, ch)

        # ── Derived: 组织变动 (org events) ──
        for oe in fact.org_events:
            participants = []
            if oe.member:
                participants.append(oe.member)
            summary = f"{oe.member or '?'} {oe.action} {oe.org_name}"
            if oe.role:
                summary += f" ({oe.role})"
            _add(summary, "组织变动", "medium", participants, None, ch)

        # ── Derived: 关系变化 (relationship changes) ──
        _KINSHIP_RELATION_TYPES = {
            "父子", "父女", "母子", "母女", "兄弟", "兄妹", "姐弟", "姐妹",
            "叔侄", "姑侄", "祖孙", "表亲",
        }
        for rel in fact.relationships:
            key = (min(rel.person_a, rel.person_b), max(rel.person_a, rel.person_b))
            old_type = prev_relations.get(key)
            prev_relations[key] = rel.relation_type
            # Only emit when explicitly new or changed
            if rel.is_new and old_type is None:
                verb = "揭示" if rel.relation_type in _KINSHIP_RELATION_TYPES else "建立"
                summary = f"{rel.person_a} 与 {rel.person_b} {verb}{rel.relation_type}关系"
                if rel.evidence:
                    summary += f"（{rel.evidence[:30]}）"
                _add(summary, "关系变化", "medium",
                     [rel.person_a, rel.person_b], None, ch)
            elif rel.previous_type and rel.previous_type != rel.relation_type:
                summary = f"{rel.person_a} 与 {rel.person_b} 关系变化：{rel.previous_type}→{rel.relation_type}"
                _add(summary, "关系变化", "high",
                     [rel.person_a, rel.person_b], None, ch)

    # ── Compute suggested defaults ──
    suggested_hidden_types = ["角色登场", "物品交接"]
    suggested_min_swimlane = 5 if len(swimlanes) > 100 else 3 if len(swimlanes) > 30 else 1

    return {
        "events": events,
        "swimlanes": dict(swimlanes),
        "suggested_hidden_types": suggested_hidden_types,
        "suggested_min_swimlane": suggested_min_swimlane,
        "total_swimlanes": len(swimlanes),
    }

# 原 layout.py 末尾的通用事实常量（layout 随 geo/地图链归档后迁来，2026-09-21）
_ITEM_NOISE_ACTIONS = {"出现", "存在", "提及"}
_MIN_APPEARANCE_CHAPTERS = 3  # characters must appear in ≥ N chapters to get a 登场 event
_MAJOR_PARTICIPANT_THRESHOLD = 5  # ≥ N participants → is_major
