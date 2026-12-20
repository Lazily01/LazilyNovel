from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import Counter
from src.infra.context_budget import get_budget
from src.models.chapter_fact import ChapterFact


def _hits_chapter_text(terms: list[str] | tuple[str, ...] | set[str], chapter_text: str) -> bool:
    """Return True if any specific label (len >= 2) appears literally in chapter_text."""
    if not chapter_text:
        return False
    return any(isinstance(t, str) and len(t) >= 2 and t in chapter_text for t in terms)


class LedgerMixin:
    def _build_organization_ledger_section(
        self, chapter_facts: list[ChapterFact], *, chapter_text: str = "",
    ) -> str:
        """Build the registered-organization ledger for context injection.

        Aggregates org_names from preceding facts with their types and
        appearance counts, prioritizing organizations referenced in chapter_text.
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
            key=lambda kv: (
                0 if _hits_chapter_text((kv[0],), chapter_text) else 1,
                -len(kv[1]["chapters"]),
                kv[0],
            ),
        )
        budget = get_budget()
        limit = 40 if budget.context_window > 16384 else 30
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
        self, chapter_facts: list[ChapterFact], *, chapter_text: str = "",
    ) -> str:
        """Build the registered-character roster using hybrid recall + core anchors.

        Priority:
        1. Legacy/active characters (or their aliases) matching current chapter_text
        2. Top core anchors by whole-novel frequency
        3. Recently active characters in trailing chapters
        This prevents amnesia on 500+ chapter novels when early characters return.
        """
        if not chapter_facts:
            return ""

        freq: Counter[str] = Counter()
        aliases: dict[str, list[str]] = {}
        character_ids: dict[str, str] = {}
        last_seen: dict[str, int] = {}
        for fact in chapter_facts:
            for ch in fact.characters:
                name = ch.name.strip()
                if not name:
                    continue
                freq[name] += 1
                last_seen[name] = max(last_seen.get(name, 0), fact.chapter_id)
                if ch.character_id:
                    character_ids[name] = ch.character_id
                entry = aliases.setdefault(name, [])
                for alias in ch.new_aliases:
                    if alias and alias not in entry:
                        entry.append(alias)

        budget = get_budget()
        limit = 40 if budget.context_window > 16384 else 20
        selected: list[str] = []
        seen: set[str] = set()

        # Bucket 1: Current-chapter exact/alias hits across entire book history
        if chapter_text:
            hits = [
                name for name, _ in freq.most_common()
                if _hits_chapter_text([name, *aliases.get(name, ())], chapter_text)
            ]
            for name in hits:
                if len(selected) >= limit:
                    break
                if name not in seen:
                    seen.add(name)
                    selected.append(name)

        # Bucket 2: Top core anchors by cumulative frequency
        core_cap = max(8, limit // 3)
        for name, _ in freq.most_common(core_cap):
            if len(selected) >= limit:
                break
            if name not in seen:
                seen.add(name)
                selected.append(name)

        # Bucket 3: Recent window recency then overall frequency
        for name, _ in sorted(last_seen.items(), key=lambda kv: (-kv[1], -freq[kv[0]])):
            if len(selected) >= limit:
                break
            if name not in seen:
                seen.add(name)
                selected.append(name)

        top = selected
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
        chapter_text: str = "",
    ) -> str:
        """Build the open-foreshadowing ledger for context injection.

        Aggregates foreshadowing entries from preceding chapters, keeping only
        those whose latest status is pending (open threads). Prioritizes threads
        whose name/related actors appear in chapter_text so long-running open
        threads are still surfaced after dozens of chapters.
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
        related_by_id = {
            item["canonical_id"]: item.get("related") or []
            for item in projected
        }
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

        ranked_items = list(ledger.values())
        if chapter_text:
            ranked_items.sort(
                key=lambda item: (
                    0 if _hits_chapter_text([item["name"], *related_by_id.get(item["id"], [])], chapter_text) else 1,
                    -(item.get("source_chapter") or 0),
                )
            )
        budget = get_budget()
        max_fs = 18 if budget.context_window > 16384 else 10
        lines = ["### 待核伏笔候选（只可引用下列完整 ID；候选未列出时不得自动回收）"]
        for item in ranked_items[:max_fs]:
            lines.append("FS_CANDIDATE " + json.dumps(item, ensure_ascii=False))
        return "\n".join(lines)

    def _aggregate_characters(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact],
        *, chapter_text: str = "",
    ) -> dict[str, dict]:
        """Aggregate character info, prioritizing chapter_text hits, core anchors, and recent window."""
        chars: dict[str, dict] = {}
        freq: Counter[str] = Counter()
        for fact in all_facts:
            for ch in fact.characters:
                freq[ch.name] += 1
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

        recent_names: set[str] = set()
        for fact in recent_facts:
            for ch in fact.characters:
                recent_names.add(ch.name)

        text_hit_names: set[str] = set()
        if chapter_text:
            for name, info in chars.items():
                if _hits_chapter_text([name, *info["aliases"]], chapter_text):
                    text_hit_names.add(name)

        core_names = {name for name, _ in freq.most_common(12)}
        keep_names = recent_names | text_hit_names | core_names

        ordered: dict[str, dict] = {}
        # Maintain strict priority order for downstream [:char_limit] truncation
        for bucket in (
            sorted(text_hit_names, key=lambda n: -freq[n]),
            sorted(core_names - text_hit_names, key=lambda n: -freq[n]),
            sorted(keep_names - text_hit_names - core_names, key=lambda n: -freq[n]),
        ):
            for name in bucket:
                if name in chars and name not in ordered:
                    ordered[name] = chars[name]
        return ordered

    def _aggregate_relationships(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact],
        *, active_names: set[str] | None = None, chapter_text: str = "",
    ) -> list[dict]:
        """Aggregate relationships involving active, recalled, or recent characters."""
        pair_map: dict[tuple[str, str], str] = {}
        for fact in all_facts:
            for rel in fact.relationships:
                key = tuple(sorted([rel.person_a, rel.person_b]))
                pair_map[key] = rel.relation_type

        if active_names is None:
            active_names = set()
            for fact in recent_facts:
                for ch in fact.characters:
                    active_names.add(ch.name)

        result = []
        for (a, b), rtype in pair_map.items():
            if a in active_names or b in active_names:
                hit_score = int(_hits_chapter_text((a,), chapter_text)) + int(_hits_chapter_text((b,), chapter_text))
                result.append({"a": a, "b": b, "type": rtype, "_score": hit_score})
        result.sort(key=lambda r: -r.pop("_score"))
        return result

    def _aggregate_locations(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact],
        *, chapter_text: str = "",
    ) -> dict[str, dict]:
        """Aggregate known locations, prioritizing current chapter_text matches then frequency."""
        locs: dict[str, dict] = {}
        mention_counts: dict[str, int] = {}
        for fact in all_facts:
            for loc in fact.locations:
                mention_counts[loc.name] = mention_counts.get(loc.name, 0) + 1
                if loc.name not in locs:
                    locs[loc.name] = {"type": loc.type, "parent": loc.parent}
                elif loc.parent and not locs[loc.name].get("parent"):
                    locs[loc.name]["parent"] = loc.parent

        sorted_locs = dict(
            sorted(
                locs.items(),
                key=lambda x: (
                    0 if _hits_chapter_text((x[0],), chapter_text) else 1,
                    -mention_counts.get(x[0], 0),
                ),
            )
        )
        return sorted_locs

    def _aggregate_items(
        self, all_facts: list[ChapterFact], recent_facts: list[ChapterFact],
        *, chapter_text: str = "",
    ) -> dict[str, dict]:
        """Keep sourced actions, recalling items referenced in current chapter_text across history."""
        items: dict[str, dict] = {}
        for fact in all_facts:
            for ie in fact.item_events:
                if ie.item_name not in items:
                    items[ie.item_name] = {"type": ie.item_type, "records": []}
                records = items[ie.item_name]['records']
                records.append({'chapter': fact.chapter_id, 'action': ie.action,
                    'actor': ie.actor, 'recipient': ie.recipient, 'description': ie.description})
                if len(records) > 4:
                    del records[1]

        recent_item_names = set()
        for fact in recent_facts:
            for ie in fact.item_events:
                recent_item_names.add(ie.item_name)

        text_hit_items = {
            name for name in items
            if _hits_chapter_text((name,), chapter_text)
        }
        keep_names = recent_item_names | text_hit_items
        ordered: dict[str, dict] = {}
        for name in sorted(keep_names, key=lambda n: (0 if n in text_hit_items else 1, -len(items[n]["records"]))):
            if name in items:
                ordered[name] = items[name]
        return ordered
