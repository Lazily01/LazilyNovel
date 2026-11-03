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
        character_ids: dict[str, str] = {}
        for fact in chapter_facts:
            for ch in fact.characters:
                name = ch.name.strip()
                if not name:
                    continue
                freq[name] += 1
                if ch.character_id:
                    character_ids[name] = ch.character_id
                entry = aliases.setdefault(name, [])
                for alias in ch.new_aliases:
                    if alias and alias not in entry:
                        entry.append(alias)

        budget = get_budget()
        limit = 40 if budget.context_window > 16384 else 20
        top = [name for name, _ in freq.most_common(limit)]
        from src.extraction.local_participants import participation_quote, display_local_name
        latest = max(chapter_facts, key=lambda value: value.chapter_id)
        local_notes = [f"- 第{latest.chapter_id}章未实名 {display_local_name(value.name)}：{participation_quote(latest, value)[:100]}"
                       for value in latest.local_participants if participation_quote(latest, value)]
        if not top:
            return "\n".join(["### 上章未实名参与者（不能按同称呼认定跨章身份，不编造姓名）", *local_notes[:6]]) if local_notes else ""

        lines = ["### 已登记人物（请复用这些名称；有 ID 的必须原样复用 character_id，不要为新角色发明新称呼）"]
        for name in top:
            alias_str = "、".join(aliases[name][:3])
            meta = []
            if character_ids.get(name):
                meta.append(f"ID：{character_ids[name]}")
            if alias_str:
                meta.append(f"别名：{alias_str}")
            lines.append(f"- {name}（{'；'.join(meta)}）" if meta else f"- {name}")
        if local_notes:
            lines.extend(["### 上章未实名参与者（不能按同称呼认定跨章身份，不编造姓名）", *local_notes[:6]])
        return "\n".join(lines)

    def _build_foreshadowing_ledger_section(
        self, chapter_facts: list[ChapterFact], *, verified: list[dict] | None = None,
    ) -> str:
        """Build the open-foreshadowing ledger for context injection.

        Aggregates foreshadowing entries from preceding chapters, keeping only
        those whose latest status is pending (open threads). Tells the LLM
        what is still unresolved so it can emit paid_off entries when the
        current chapter resolves one. Closed/dropped threads are omitted.
        """
        if not chapter_facts:
            return ""

        import json

        from src.services.foreshadowing_service import _project_foreshadowing

        # Reuse the same identities as the visible memory projection. A name
        # can refer to distinct objects; reconstructing IDs from names loses
        # same-name seeds and the evidence suffix used within one chapter.
        projected, _ = _project_foreshadowing(chapter_facts[0].novel_id, chapter_facts, {})
        sources = {fact.chapter_id: fact.source_digest for fact in chapter_facts}
        ledger = {
            item["canonical_id"]: {
                "id": item["canonical_id"], "name": item["name"],
                "plan_foreshadow_id": item.get("plan_foreshadow_id"),
                "source_chapter": item["source_chapter"],
                "source_digest": sources.get(item["source_chapter"], ""),
                "content": item["content"][:500], "truncated": len(item["content"]) > 500,
            }
            for item in projected if item["source_chapter"] is not None
        }
        if verified is not None:
            pending_ids = {item["canonical_id"] for item in verified if item["status"] == "pending"}
            ledger = {identity: item for identity, item in ledger.items() if identity in pending_ids}
        if not ledger:
            return ""
        lines = ["### 待核伏笔候选（只可引用下列完整 ID；候选未列出时不得自动回收）"]
        for item in list(ledger.values())[:10]:
            lines.append("FS_CANDIDATE " + json.dumps(item, ensure_ascii=False))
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
        """Keep sourced actions; names and actors do not prove unique custody."""
        items: dict[str, dict] = {}
        for fact in all_facts:
            for ie in fact.item_events:
                if ie.item_name not in items:
                    items[ie.item_name] = {"type": ie.item_type, "records": []}
                records = items[ie.item_name]['records']
                records.append({'chapter': fact.chapter_id, 'action': ie.action,
                    'actor': ie.actor, 'recipient': ie.recipient, 'description': ie.description})
                # Preserve the first source plus recent changes without a
                # separate ownership state machine or unbounded prompt growth.
                if len(records) > 4:
                    del records[1]

        # Filter to recently mentioned items
        recent_item_names = set()
        for fact in recent_facts:
            for ie in fact.item_events:
                recent_item_names.add(ie.item_name)

        return {name: info for name, info in items.items() if name in recent_item_names}
