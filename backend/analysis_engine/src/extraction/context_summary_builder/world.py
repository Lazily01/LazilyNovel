from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from collections import Counter
from src.db import entity_dictionary_store, world_structure_store
from src.infra.context_budget import get_budget
from src.models.chapter_fact import ChapterFact
from src.models.world_structure import WorldStructure
class WorldMixin:
    @staticmethod
    def _build_macro_hub_section(
        location_parents: dict[str, str] | None,
        location_tiers: dict[str, str] | None,
    ) -> str:
        """Build macro hub section: depth-5 hierarchy tree for contextual anchoring.

        v0.67: Upgraded from flat depth-1 list to depth-3 indented tree.
        v0.67.1: Upgraded to depth-5 with adaptive root children count.
        Deeper trees give the extraction LLM intermediate parent knowledge
        so it outputs 东厕→三清观 (not →车迟国).
        """
        if not location_parents:
            return ""

        # 1. Find uber-root
        children_set = set(location_parents.keys())
        parent_counts: Counter = Counter()
        for p in location_parents.values():
            if p not in children_set:
                parent_counts[p] += 1
        if not parent_counts:
            return ""
        uber_root = parent_counts.most_common(1)[0][0]

        # 2. Build children map
        children_map: dict[str, list[str]] = {}
        for child, parent in location_parents.items():
            children_map.setdefault(parent, []).append(child)

        # 3. Count descendants (recursive)
        _desc_cache: dict[str, int] = {}

        def _count_desc(node: str, visited: set) -> int:
            if node in _desc_cache:
                return _desc_cache[node]
            if node in visited:
                return 0
            visited.add(node)
            kids = children_map.get(node, [])
            total = len(kids)
            for k in kids:
                total += _count_desc(k, visited)
            _desc_cache[node] = total
            return total

        # 4. Build indented tree (depth adapts to token budget)
        lines = [
            "### 地理框架（请参考此框架填写 parent，parent 应填直接上级，不要跳层）",
        ]

        # Adaptive depth: cloud models (context≥32K) get depth 5; local get depth 3
        budget = get_budget()
        is_deep = budget.context_max_chars >= 12000  # cloud threshold
        _MAX_DEPTH = 5 if is_deep else 3
        # Adaptive children limits: show more at shallow depth, fewer at deep
        _MAX_CHILDREN_BY_DEPTH = (
            {0: 20, 1: 12, 2: 8, 3: 6, 4: 4} if is_deep
            else {0: 10, 1: 8, 2: 6}
        )

        def _render_subtree(node: str, depth: int):
            """Render a subtree with indentation."""
            kids = children_map.get(node, [])
            if not kids or depth >= _MAX_DEPTH:
                return
            # Sort by descendant count (most important first)
            kids_with_desc = [(k, _count_desc(k, set())) for k in kids]
            kids_with_desc.sort(key=lambda x: -x[1])

            max_show = _MAX_CHILDREN_BY_DEPTH.get(depth, 4)
            shown = kids_with_desc[:max_show]
            indent = "  " * depth
            for kid_name, desc_count in shown:
                tier_str = ""
                if location_tiers:
                    t = location_tiers.get(kid_name, "")
                    if t:
                        tier_str = f" [{t}]"
                if desc_count > 0:
                    lines.append(f"{indent}- {kid_name}{tier_str}（{desc_count}处下属）")
                    _render_subtree(kid_name, depth + 1)
                else:
                    lines.append(f"{indent}- {kid_name}{tier_str}")

            overflow = len(kids_with_desc) - max_show
            if overflow > 0:
                lines.append(f"{indent}- ...+{overflow}处")

        # Start from uber_root's children
        root_kids = children_map.get(uber_root, [])
        if not root_kids:
            return ""

        # ── v0.67: Dynamic hard rules from hierarchy structure ──
        # Addresses 3 root causes found via golden standard analysis:
        # 1. "西牛贺洲" omitted as parent 77 times (31% of all errors)
        # 2. Independent regions confused as parent-child (天庭→傲来国)
        # 3. LLM invents non-existent intermediate layers (灵山胜境)
        lines.append("**⚠️ 三条硬规则：**")

        continent_kids = [
            k for k in root_kids
            if location_tiers and location_tiers.get(k) == "continent"
        ]
        if continent_kids:
            lines.append(
                f"1. 以下大区域是顶级区域：{'、'.join(continent_kids[:8])}。"
                f"本章出现的国/山/河如果在这些区域内，"
                f"parent 应填所属的大区域（如某国→{continent_kids[0]}），"
                f"**不要填「{uber_root}」**"
            )

        independent_regions = [
            k for k in root_kids
            if location_tiers and location_tiers.get(k) in ("continent", "region")
            and children_map.get(k)
        ]
        if len(independent_regions) >= 2:
            names = "、".join(independent_regions[:6])
            lines.append(
                f"2. {names} 是**互相独立**的区域，它们各自直属「{uber_root}」，"
                f"不要把一个区域当作另一个区域的 parent"
            )

        lines.append(
            "3. **不要创造原文中不存在的中间地名**作为 parent。"
            "如果不确定 parent 是谁，留空比填错好"
        )

        root_kids_desc = [(k, _count_desc(k, set())) for k in root_kids]
        root_kids_desc.sort(key=lambda x: -x[1])

        # Adaptive root children: show up to 20 (after freq tiering, typically ~20-30)
        _ROOT_MAX = _MAX_CHILDREN_BY_DEPTH[0]
        for kid_name, desc_count in root_kids_desc[:_ROOT_MAX]:
            tier_str = ""
            if location_tiers:
                t = location_tiers.get(kid_name, "")
                if t:
                    tier_str = f" [{t}]"
            lines.append(f"- **{kid_name}**{tier_str}（{desc_count}处下属）")
            _render_subtree(kid_name, 1)

        overflow = len(root_kids_desc) - _ROOT_MAX
        if overflow > 0:
            lines.append(f"- ...+{overflow}个区域")

        return "\n".join(lines) if len(lines) > 2 else ""

    @staticmethod
    def _build_upward_chain(
        location: str,
        location_parents: dict[str, str] | None,
    ) -> list[str]:
        """Build hierarchy chain from root down to the given location."""
        if not location_parents:
            return [location]

        chain = [location]
        visited = {location}
        current = location
        while current in location_parents:
            parent = location_parents[current]
            if parent in visited:
                break
            chain.append(parent)
            visited.add(parent)
            current = parent

        chain.reverse()  # Root first
        return chain

    @staticmethod
    def _format_hierarchy_chains(
        locations: dict[str, dict],
        location_parents: dict[str, str] | None,
    ) -> str:
        """Build hierarchy chain text from authoritative location_parents.

        Returns a section like:
            ### 已知地点层级
            陕西 (省) > 铜州 (市) > 双水县 (县) > 石圪节公社 (公社) > 双水村 (村庄)
            双水村 (村庄) > 金家湾 (自然村)
        """
        if not location_parents:
            return ""

        # Build children map: parent → list of children
        children_map: dict[str, list[str]] = {}
        for child, parent in location_parents.items():
            children_map.setdefault(parent, []).append(child)

        # Find roots: nodes that are parents but not children
        all_children = set(location_parents.keys())
        all_parents = set(location_parents.values())
        roots = all_parents - all_children

        # Build chains from each root via DFS
        chains: list[list[str]] = []

        def _build_chain(node: str, current_chain: list[str], visited: set[str]) -> None:
            if node in visited:
                return  # cycle protection
            visited.add(node)
            current_chain.append(node)
            kids = children_map.get(node, [])
            if not kids:
                # Leaf — record chain if length >= 2
                if len(current_chain) >= 2:
                    chains.append(list(current_chain))
            else:
                for kid in kids:
                    _build_chain(kid, current_chain, visited)
            current_chain.pop()
            visited.discard(node)

        for root in roots:
            _build_chain(root, [], set())

        if not chains:
            return ""

        # Sort by chain length descending, take top-N
        chains.sort(key=len, reverse=True)
        max_chains = get_budget().max_hierarchy_chains

        lines = [
            "### 已知地点层级",
            "（本章如出现新建筑/房间，请查看上述层级中是否有合适的 parent）",
        ]
        seen_chains: set[str] = set()
        for chain in chains[:max_chains]:
            parts = []
            for name in chain:
                loc_type = locations.get(name, {}).get("type", "")
                if loc_type:
                    parts.append(f"{name} ({loc_type})")
                else:
                    parts.append(name)
            chain_str = " > ".join(parts)
            if chain_str not in seen_chains:
                seen_chains.add(chain_str)
                lines.append(chain_str)

        return "\n".join(lines) if len(lines) > 1 else ""

    @staticmethod
    def _build_geo_state_section(
        chapter_facts: list[ChapterFact],
        chapter_num: int,
        location_parents: dict[str, str] | None,
        location_tiers: dict[str, str] | None,
    ) -> str:
        """Build geographic state document from accumulated chapter knowledge.

        This is the "geographic diary" — a structured summary of confirmed
        spatial knowledge that gives the extraction LLM full geographic context.

        Contains:
        1. Journey progress — where the characters have traveled so far
        2. Extraction rules — what NOT to extract (generic room names, etc.)
        3. Current location context — where the story is right now

        Injected into each chapter's LLM prompt to prevent:
        - Over-extraction of generic room names (方丈/禅堂)
        - Wrong parent assignments (LLM can see confirmed hierarchy)
        - Direction inversions (LLM knows which locations are larger)
        """
        if not chapter_facts:
            # No prior chapters — return static rules only
            return (
                "### 地点提取规则\n"
                "- 仅提取专有地名，不提取通用建筑名（方丈、禅堂、客房、前殿、后院等）\n"
                "- 不要合成 X国城池、X国皇宫 等复合名，直接用原文地名\n"
                "- X处 如果 X 是人名则不是地点（如 贾母处）\n"
                "- parent 必须是直接上级，不要跳层"
            )

        lines: list[str] = []

        # ── 1. Journey progress ──
        # Extract primary setting from each chapter to build travel path
        settings: list[tuple[int, str]] = []
        for fact in chapter_facts:
            ch = fact.chapter_id
            # Find the most mentioned location in this chapter
            loc_freq: Counter = Counter()
            for loc in (fact.locations or []):
                if loc.name and loc.role == "setting":
                    loc_freq[loc.name] += 1
            if not loc_freq:
                for loc in (fact.locations or []):
                    if loc.name:
                        loc_freq[loc.name] += 1
            if loc_freq:
                top_loc = loc_freq.most_common(1)[0][0]
                if not settings or settings[-1][1] != top_loc:
                    settings.append((ch, top_loc))

        if settings:
            lines.append("### 旅程进度")
            # Compact: show last 10 stops
            recent = settings[-10:]
            path_parts = []
            for ch, loc in recent:
                # Add tier info if available
                tier = (location_tiers or {}).get(loc, "")
                tier_tag = f"({tier})" if tier else ""
                path_parts.append(f"{loc}{tier_tag}")
            lines.append("最近路线: " + " → ".join(path_parts))
            lines.append(f"当前位于: **{settings[-1][1]}** (第{settings[-1][0]}回)")
            lines.append("")

        # ── 2. Extraction rules ──
        lines.append("### 地点提取规则")
        lines.append("- 仅提取专有地名，不提取通用建筑名（方丈、禅堂、客房、前殿、后院、草亭、东廊等）")
        lines.append('- 不要合成 X国城池、X国皇宫 等复合名，直接用原文中出现的地名')
        lines.append('- 方位描述不是地名（东关厢、前殿宇、南门头 等临时方位不要提取为独立地点）')
        lines.append('- X处 如果 X 是人名则不是地点')
        lines.append("- parent 必须是直接上级，不要跳层")
        lines.append("- 物品不是地点（龙床、铁笼、油锅、芭蕉树等不要提取）")

        # Dynamic rule: if we're on a westward journey, new locations default to 西牛贺洲
        if settings and location_tiers:
            current = settings[-1][1]
            # Check if current location is in 西牛贺洲 subtree
            if location_parents:
                chain = []
                node = current
                for _ in range(10):
                    p = location_parents.get(node)
                    if not p:
                        break
                    chain.append(p)
                    node = p
                if "西牛贺洲" in chain:
                    lines.append("- 当前在西牛贺洲境内，新发现的山/洞/国/城 parent 默认填写其所在的已知国家或西牛贺洲")

        return "\n".join(lines) if lines else ""

    async def _build_world_structure_section(self, novel_id: str) -> str:
        """Load WorldStructure and format as context section. Returns empty if trivial."""
        try:
            ws = await world_structure_store.load(novel_id)
        except Exception:
            return ""
        if ws is None:
            return ""
        return self._format_world_structure(ws)

    async def _build_dictionary_section(self, novel_id: str, *, chapter_text: str = "") -> str:
        """Build entity dictionary section from pre-scan results.

        Combines naming entries, current-chapter text matches (active recall),
        and top-100 high-frequency entries so distant legacy entities appearing
        in later chapters are still hinted cleanly.
        """
        try:
            dictionary = await entity_dictionary_store.get_all(novel_id)
        except Exception:
            return ""
        if not dictionary:
            return ""

        naming_entries = [e for e in dictionary if e.source == "naming"]
        naming_names = {e.name for e in naming_entries}

        # Active recall: pull dictionary entries (name or aliases) present in chapter_text
        recalled_entries = []
        if chapter_text:
            for e in dictionary:
                if e.name in naming_names:
                    continue
                terms = [e.name, *(e.aliases or [])]
                if any(isinstance(t, str) and len(t) >= 2 and t in chapter_text for t in terms):
                    recalled_entries.append(e)
        recalled_names = {e.name for e in recalled_entries}

        top = dictionary[:100]
        freq_entries = [
            e for e in top
            if e.name not in naming_names and e.name not in recalled_names
        ]
        freq_entries = [*recalled_entries, *freq_entries][:120]

        lines: list[str] = []

        # ── Naming entries first (with emphasis) ──
        if naming_entries:
            lines.append("### 文中明确命名的实体（必须使用完整名称提取）")
            lines.append(
                '以下名称在原文中通过"叫作/名叫/绰号"等方式明确引入，'
                "提取时务必使用完整名称，不要截断：",
            )
            for entry in naming_entries:
                line = f"- **{entry.name}**（{entry.entity_type}）"
                if entry.aliases:
                    safe = [a for a in entry.aliases if len(a) <= 12 or "·" in a][:2]
                    if safe:
                        line += f" 可能别名：{'、'.join(safe)}（需文本确认）"
                lines.append(line)
            lines.append("")

        # ── High-frequency & chapter-recalled entries ──
        lines.append("### 本书高频实体参考")
        lines.append(
            "以下实体在全书中高频出现或在本章正文被提及，提取时请特别注意不要遗漏"
            "（仅供参考，仍以原文为准）：",
        )
        lines.append(
            "⚠️ 下方「可能别名」仅为预扫描猜测，必须在本章原文中"
            "找到明确依据才能作为 new_aliases 输出。不同的人绝不能互为别名。",
        )
        for entry in freq_entries:
            line = f"- {entry.name}（{entry.entity_type}，出现{entry.frequency}次）"
            if entry.aliases:
                safe = [a for a in entry.aliases if len(a) <= 12 or "·" in a][:2]
                if safe:
                    line += f" 可能别名：{'、'.join(safe)}（需文本确认）"
            lines.append(line)

        return "\n".join(lines)

    @staticmethod
    def _format_world_structure(ws: WorldStructure) -> str:
        """Format WorldStructure as a concise summary.

        Cloud mode: ≤ 1500 chars; Local mode: ≤ 800 chars.
        Returns empty string if the structure is trivially default.
        """
        has_regions = any(layer.regions for layer in ws.layers)
        has_extra_layers = len(ws.layers) > 1
        has_portals = bool(ws.portals)

        if not has_regions and not has_extra_layers and not has_portals:
            return ""

        lines: list[str] = ["### 已知世界结构"]

        for layer in ws.layers:
            if layer.regions:
                region_parts = []
                for r in layer.regions[:10]:
                    dir_str = f"({r.cardinal_direction})" if r.cardinal_direction else ""
                    region_parts.append(f"{r.name}{dir_str}")
                lines.append(f"- {layer.name}区域: {', '.join(region_parts)}")

        for layer in ws.layers:
            if layer.layer_id == "overworld":
                continue
            # Collect locations assigned to this layer
            locs = [
                name for name, lid in ws.location_layer_map.items()
                if lid == layer.layer_id
            ]
            if locs:
                locs_str = ", ".join(locs[:8])
                lines.append(f"- {layer.name} ({layer.layer_id}): {locs_str}")
            elif layer.layer_id not in ("overworld",):
                lines.append(f"- {layer.name} ({layer.layer_id})")

        if ws.portals:
            portal_parts = []
            for p in ws.portals[:5]:
                portal_parts.append(
                    f"{p.name} ({p.source_layer} ↔ {p.target_layer})"
                )
            lines.append(f"- 传送门: {', '.join(portal_parts)}")

        result = "\n".join(lines)
        ws_max = get_budget().world_summary_chars
        if len(result) > ws_max:
            result = result[:ws_max - 3] + "..."
        return result
