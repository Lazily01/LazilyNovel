from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import Counter
from src.infra.context_budget import get_budget
from src.models.chapter_fact import ChapterFact
class LedgerMixin:
    def _build_organization_ledger_section(
        self, chapter_facts: list[ChapterFact],
    ) -> str:
        """Build the registered-organization ledger for context injection.

        Aggregates org_names from preceding facts with their types and
        appearance counts. Instructs the LLM that these names are
        organizations, not people — the single-chapter extractor has no
        cross-chapter memory, so without this it re-extracts known
        organizations as characters (萧家/云岚宗 appearing as persons).
        """
        if not chapter_facts:
            return ""

        orgs: dict[str, dict] = {}
        for fact in chapter_facts:
            for oe in fact.org_events:
                name = (oe.org_name or "").strip()
                if not name:
                    continue
                entry = orgs.setdefault(name, {"org_type": "", "chapters": set()})
                entry["chapters"].add(fact.chapter_id)
                if oe.org_type and not entry["org_type"]:
                    entry["org_type"] = oe.org_type

        if not orgs:
            return ""

        ranked = sorted(
            orgs.items(),
            key=lambda kv: (-len(kv[1]["chapters"]), kv[0]),
        )
        limit = 30
        lines = [
            "### 已登记组织（这些是组织/势力，请勿提取为人物）"
        ]
        for name, info in ranked[:limit]:
            org_type = info["org_type"]
            if org_type:
                lines.append(f"- {name}（{org_type}）")
            else:
                lines.append(f"- {name}")
        return "\n".join(lines)

    def _build_character_roster_section(
        self, chapter_facts: list[ChapterFact],
    ) -> str:
        """Build the registered-character roster section.

        Aggregates character names + aliases from preceding facts, ordered by
        appearance frequency, capped by context budget. Instructs the LLM to
        reuse established names — the main lever against cross-chapter alias
        drift (e.g. the same character extracted under new names every chapter).
        """
        if not chapter_facts:
            return ""

        freq: Counter[str] = Counter()
        aliases: dict[str, list[str]] = {}
        for fact in chapter_facts:
            for ch in fact.characters:
                name = ch.name.strip()
                if not name:
                    continue
                freq[name] += 1
                entry = aliases.setdefault(name, [])
                for alias in ch.new_aliases:
                    if alias and alias not in entry:
                        entry.append(alias)

        budget = get_budget()
        limit = 40 if budget.context_window > 16384 else 20
        top = [name for name, _ in freq.most_common(limit)]
        if not top:
            return ""

        lines = ["### 已登记人物（请复用这些名称，不要为新角色发明新称呼）"]
        for name in top:
            alias_str = "、".join(aliases[name][:3])
            if alias_str:
                lines.append(f"- {name}（别名：{alias_str}）")
            else:
                lines.append(f"- {name}")
        return "\n".join(lines)

    def _build_foreshadowing_ledger_section(
        self, chapter_facts: list[ChapterFact],
    ) -> str:
        """Build the open-foreshadowing ledger for context injection.

        Aggregates foreshadowing entries from preceding chapters, keeping only
        those whose latest status is pending (open threads). Tells the LLM
        what is still unresolved so it can emit paid_off entries when the
        current chapter resolves one. Closed/dropped threads are omitted.
        """
        if not chapter_facts:
            return ""

        ledger: dict[str, dict] = {}
        for fact in chapter_facts:
            for fs in fact.foreshadowing:
                name = (fs.name or "").strip()
                if not name:
                    continue
                ch = fact.chapter_id
                entry = ledger.get(name)
                if entry is None:
                    ledger[name] = {
                        "content": (fs.content or "").strip(),
                        "status": fs.status or "pending",
                        "first_chapter": ch,
                        "last_chapter": ch,
                    }
                elif ch >= entry["last_chapter"]:
                    entry.update({
                        "content": (fs.content or "").strip(),
                        "status": fs.status or "pending",
                        "last_chapter": ch,
                    })

        open_items = [
            (name, info) for name, info in ledger.items()
            if info["status"] == "pending"
        ]
        if not open_items:
            return ""

        # Order by EARLIEST-planted first (not most recent): resolutions in
        # later chapters overwhelmingly pay off old threads (一乐的身世 was
        # planted in the opening chapters and resolved near the end), while
        # recently-planted threads are usually still developing. Capping to 10
        # with "recent first" meant the very threads due for payoff were
        # pushed out of the ledger.
        open_items.sort(key=lambda x: x[1]["first_chapter"])
        limit = 10
        lines = [
            "### 未回收伏笔（若本章揭晓了其中某条，请输出同名伏笔且 status=paid_off）"
        ]
        for name, info in open_items[:limit]:
            content = info["content"][:60]
            lines.append(f"- {name}：{content}")
        return "\n".join(lines)

    def _aggregate_characters(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact]
    ) -> dict[str, dict]:
        """Aggregate character info, prioritizing recently active characters."""
        # Collect all known characters
        chars: dict[str, dict] = {}
        for fact in all_facts:
            for ch in fact.characters:
                if ch.name not in chars:
                    chars[ch.name] = {"aliases": [], "abilities": []}
                entry = chars[ch.name]
                for alias in ch.new_aliases:
                    if alias not in entry["aliases"]:
                        entry["aliases"].append(alias)
                for ab in ch.abilities_gained:
                    label = f"{ab.dimension}:{ab.name}"
                    if label not in entry["abilities"]:
                        entry["abilities"].append(label)

        # Filter to recently active
        recent_names = set()
        for fact in recent_facts:
            for ch in fact.characters:
                recent_names.add(ch.name)

        return {name: info for name, info in chars.items() if name in recent_names}

    def _aggregate_relationships(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact]
    ) -> list[dict]:
        """Aggregate relationships, keeping latest type per pair."""
        # Track latest relationship per pair
        pair_map: dict[tuple[str, str], str] = {}
        for fact in all_facts:
            for rel in fact.relationships:
                key = tuple(sorted([rel.person_a, rel.person_b]))
                pair_map[key] = rel.relation_type

        # Filter to pairs involving recently active characters
        recent_names = set()
        for fact in recent_facts:
            for ch in fact.characters:
                recent_names.add(ch.name)

        result = []
        for (a, b), rtype in pair_map.items():
            if a in recent_names or b in recent_names:
                result.append({"a": a, "b": b, "type": rtype})
        return result

    def _aggregate_locations(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact]
    ) -> dict[str, dict]:
        """Aggregate ALL known locations with mention counts.

        Unlike characters/items which are filtered to the recent window,
        locations use the full history to enable coreference resolution
        (e.g., "小城" in chapter 50 → "青牛镇" from chapter 3).
        Sorted by mention count descending so the most important locations
        appear first within the token budget.
        """
        locs: dict[str, dict] = {}
        mention_counts: dict[str, int] = {}
        for fact in all_facts:
            for loc in fact.locations:
                mention_counts[loc.name] = mention_counts.get(loc.name, 0) + 1
                if loc.name not in locs:
                    locs[loc.name] = {"type": loc.type, "parent": loc.parent}
                elif loc.parent and not locs[loc.name].get("parent"):
                    locs[loc.name]["parent"] = loc.parent

        # Sort by mention count descending
        sorted_locs = dict(
            sorted(locs.items(), key=lambda x: mention_counts.get(x[0], 0), reverse=True)
        )
        return sorted_locs

    def _aggregate_items(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact]
    ) -> dict[str, dict]:
        """Aggregate item info with latest holder."""
        items: dict[str, dict] = {}
        for fact in all_facts:
            for ie in fact.item_events:
                if ie.item_name not in items:
                    items[ie.item_name] = {"type": ie.item_type, "holder": ie.actor}
                # Update holder based on action
                if ie.action in ("获得", "赠予") and ie.recipient:
                    items[ie.item_name]["holder"] = ie.recipient
                elif ie.action == "获得":
                    items[ie.item_name]["holder"] = ie.actor
                elif ie.action in ("丢失", "损毁", "消耗"):
                    items[ie.item_name]["holder"] = "无"

        # Filter to recently mentioned items
        recent_item_names = set()
        for fact in recent_facts:
            for ie in fact.item_events:
                recent_item_names.add(ie.item_name)

        return {name: info for name, info in items.items() if name in recent_item_names}
