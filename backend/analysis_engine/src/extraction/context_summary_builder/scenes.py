from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.chapter_fact import ChapterFact
class ScenesMixin:
    def _build_scene_focus_section(
        self,
        recent_facts: list[ChapterFact],
        location_parents: dict[str, str] | None,
        locations: dict[str, dict],
    ) -> str:
        """Build 当前场景焦点 section from the most recent 3 chapters.

        Identifies the most frequently visited locations and shows their
        complete hierarchy chains, giving the LLM context for parent assignment.
        """
        if not recent_facts:
            return ""

        from collections import Counter as _Counter

        # Use the last 3 chapter facts
        last_n = recent_facts[-3:]
        loc_freq: _Counter = _Counter()
        for fact in last_n:
            for char in fact.characters:
                from src.extraction.character_locations import current_locations
                for loc in current_locations(char):
                    if loc:
                        loc_freq[loc] += 1

        if not loc_freq:
            return ""

        focus_locs = [name for name, _ in loc_freq.most_common(3)]

        lines = [
            "### 当前场景焦点",
            "（以下是最近章节中角色最频繁出现的地点及其层级链。本章如出现新的建筑/房间名称，优先将其 parent 设为下方焦点地点）",
        ]

        for loc in focus_locs:
            chain = self._build_upward_chain(loc, location_parents)
            parts = []
            for name in chain:
                loc_type = locations.get(name, {}).get("type", "")
                parts.append(f"{name} ({loc_type})" if loc_type else name)
            lines.append(" > ".join(parts))

        return "\n".join(lines) if len(lines) > 2 else ""
