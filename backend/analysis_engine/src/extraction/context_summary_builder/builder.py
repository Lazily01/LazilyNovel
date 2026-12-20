from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.infra.context_budget import get_budget
from src.services.entity_aggregator.chapter_facts import _load_chapter_facts
_ACTIVE_WINDOW = 20

from .ledger import LedgerMixin
from .scenes import ScenesMixin
from .world import WorldMixin


class ContextSummaryBuilder(WorldMixin, LedgerMixin, ScenesMixin):
    """Aggregate preceding ChapterFacts into a concise text summary."""

    async def build(
        self,
        novel_id: str,
        chapter_num: int,
        location_parents: dict[str, str] | None = None,
        location_tiers: dict[str, str] | None = None,
        *,
        chapter_text: str = "",
    ) -> str:
        """Build context summary for the given chapter.

        Args:
            novel_id: The novel ID.
            chapter_num: Current chapter number (1-indexed).
            location_parents: Authoritative parent map from WorldStructure
                (location_name → parent_name). Used to build hierarchy chains.
            location_tiers: Location tier classifications from WorldStructure
                (location_name → tier). Used for macro hub display.

        Returns context string. For early chapters with no preceding facts,
        still returns entity dictionary and world structure sections if available.
        """
        # Build summary text
        sections: list[str] = []
        budget = get_budget()

        # The shared reader uses actual chapter numbers and rejects facts from
        # edited, excluded or incomplete sources. Chapter 0 contains author
        # planning seeds and must also be available while extracting chapter 1.
        chapter_facts = await _load_chapter_facts(
            novel_id, chapter_end=chapter_num - 1, verified_only=True,
        )

        if chapter_facts:
            # Determine active window
            recent_cutoff = chapter_num - _ACTIVE_WINDOW
            recent_facts = [
                f for f in chapter_facts if f.chapter_id >= recent_cutoff
            ]
            if not recent_facts:
                recent_facts = chapter_facts[-5:]

            # Aggregate (with chapter_text active entity recall across book history)
            characters = self._aggregate_characters(
                chapter_facts, recent_facts, chapter_text=chapter_text,
            )
            relationships = self._aggregate_relationships(
                chapter_facts, recent_facts,
                active_names=set(characters.keys()),
                chapter_text=chapter_text,
            )
            locations = self._aggregate_locations(
                chapter_facts, recent_facts, chapter_text=chapter_text,
            )
            items = self._aggregate_items(
                chapter_facts, recent_facts, chapter_text=chapter_text,
            )

            char_limit = budget.char_limit
            rel_limit = budget.rel_limit
            loc_limit = budget.loc_limit
            item_limit = budget.item_limit

            if characters:
                lines = ["### 已知人物"]
                for name, info in list(characters.items())[:char_limit]:
                    parts = [name]
                    if info.get("aliases"):
                        short_aliases = [
                            a for a in info["aliases"] if len(a) <= 12 or "·" in a
                        ][:3]
                        if short_aliases:
                            parts.append(
                                f"(别名: {', '.join(short_aliases)})"
                            )
                    if info.get("abilities"):
                        parts.append(
                            f"[{', '.join(info['abilities'][:3])}]"
                        )
                    lines.append("- " + " ".join(parts))
                sections.append("\n".join(lines))

            if relationships:
                lines = ["### 已知关系"]
                for rel in relationships[:rel_limit]:
                    lines.append(f"- {rel['a']} ↔ {rel['b']}: {rel['type']}")
                sections.append("\n".join(lines))

            # Scene focus — recent high-frequency locations with full chains
            focus_section = self._build_scene_focus_section(
                recent_facts, location_parents, locations,
            )
            if focus_section:
                sections.append(focus_section)

            # Macro hub anchoring — top-down view of major areas
            hub_section = self._build_macro_hub_section(
                location_parents, location_tiers,
            )
            if hub_section:
                sections.append(hub_section)

            # Hierarchy chains (before location list for context)
            hierarchy_section = self._format_hierarchy_chains(
                locations, location_parents,
            )
            if hierarchy_section:
                sections.append(hierarchy_section)

            if locations:
                lines = [
                    "### 已知地点",
                    '（如果本章出现"小城""那座山""此地"等泛称，'
                    '且上下文明确指代以下某个地名，请直接使用该地名，'
                    '不要将泛称作为独立地点提取）',
                ]
                for name, info in list(locations.items())[:loc_limit]:
                    desc = f"- {name} ({info['type']})"
                    # v0.67.1: Show full parent chain (up to 3 levels) instead
                    # of single parent, so LLM knows intermediate layers.
                    # e.g., "三清殿 ⊂ 三清观 ⊂ 车迟国" not "三清殿 ⊂ 车迟国"
                    if location_parents:
                        chain = self._build_upward_chain(name, location_parents)
                        if len(chain) > 1:
                            # chain is [root, ..., name], show name's ancestors
                            ancestors = chain[:-1]  # exclude self
                            # Show up to 3 levels: direct parent → grandparent → ...
                            ancestors.reverse()
                            desc += " ⊂ " + " ⊂ ".join(ancestors[:3])
                    elif info.get("parent"):
                        desc += f" ⊂ {info['parent']}"
                    lines.append(desc)
                sections.append("\n".join(lines))

            if items:
                lines = ["### 已知物品记录（同名不等于同一实物，动作人不等于所有人）"]
                for name, info in list(items.items())[:item_limit]:
                    lines.append(f"- {name} ({info['type']})")
                    for item in info['records']:
                        people = item['actor'] or '主体未明'
                        if item['recipient']:
                            people += f" → {item['recipient']}"
                        lines.append(f"  第{item['chapter']}章 {item['action']} / {people}：{(item['description'] or '')[:140]}")
                sections.append("\n".join(lines))

        # ── Always inject: world structure + entity dictionary ──
        # These are available from pre-scan and don't depend on preceding
        # chapter facts, so they must be injected even for early chapters.

        # World structure summary
        world_section = await self._build_world_structure_section(novel_id)
        if world_section:
            sections.append(world_section)

        # Geographic state document (accumulated knowledge from prior chapters)
        geo_state = self._build_geo_state_section(
            chapter_facts, chapter_num, location_parents, location_tiers,
        )
        if geo_state:
            sections.append(geo_state)

        # Entity dictionary injection (pre-scan results + active chapter matches)
        import inspect
        dict_fn = self._build_dictionary_section
        try:
            dict_sig = inspect.signature(dict_fn)
            dict_accepts_text = "chapter_text" in dict_sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in dict_sig.parameters.values()
            )
        except (TypeError, ValueError):
            dict_accepts_text = False
        dict_section = await (
            dict_fn(novel_id, chapter_text=chapter_text)
            if dict_accepts_text
            else dict_fn(novel_id)
        )
        if dict_section:
            sections.append(dict_section)

        # Registered-character roster: keeps the LLM reusing established
        # canonical names across chapters and recalls returning legacy figures.
        roster_section = self._build_character_roster_section(
            chapter_facts, chapter_text=chapter_text,
        )
        if roster_section:
            sections.append(roster_section)

        # Registered-organization ledger: tells the LLM which names are
        # organizations (萧家/云岚宗/丝厂…) so it stops extracting them as persons.
        org_section = self._build_organization_ledger_section(
            chapter_facts, chapter_text=chapter_text,
        )
        if org_section:
            sections.append(org_section)

        # Pending-foreshadowing ledger: prioritizes threads hitting current chapter.
        verified = None
        if any(f.foreshadowing for f in chapter_facts):
            from src.services.foreshadowing_service import get_foreshadowing_list
            verified = await get_foreshadowing_list(novel_id, include_planned=False, chapter_end=chapter_num - 1,
                verified_only=True)
        ledger_section = self._build_foreshadowing_ledger_section(
            chapter_facts, verified=verified, chapter_text=chapter_text,
        )
        if ledger_section:
            sections.append(ledger_section)

        if not sections:
            return ""

        summary = "\n\n".join(sections)

        max_chars = budget.context_max_chars
        if len(summary) > max_chars:
            summary = summary[:max_chars] + "\n...(已截断)"

        return summary
