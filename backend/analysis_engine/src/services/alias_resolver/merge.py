"""合并 entity_dictionary + chapter_facts 别名来源（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from collections import defaultdict

from sqlalchemy import select

from shared.models.analyzer import AnalyzerEntityDictionary, AnalyzerNovel
from src.db.database import async_session

from .canonical import _groups_to_map
from .ingest_dictionary import ingest_entity_dictionary
from .ingest_facts import ingest_chapter_facts
from .ingest_prior import apply_knowledge_prior, merge_deferred_evidence
from .union_find import _UnionFind

logger = logging.getLogger("src.services.alias_resolver")

_MAX_GROUP_SIZE = 20  # absolute cap — no character should have 20+ aliases


async def _load_alias_sources(novel_id: str, *, chapter_end: int | None = None, verified_only: bool = False):
    """Load entity_dictionary rows, chapter fact rows and novel title."""
    dict_rows = []
    novel_title = ""
    if chapter_end is None and not verified_only:
        async with async_session() as session:
            # 预扫字典/作品名先验只用于全书档案，不进入逐章事实的身份边界。
            dict_result = await session.execute(
                select(
                    AnalyzerEntityDictionary.name,
                    AnalyzerEntityDictionary.frequency,
                    AnalyzerEntityDictionary.aliases,
                    AnalyzerEntityDictionary.entity_type,
                )
                .where(AnalyzerEntityDictionary.novel_id == novel_id)
                .order_by(AnalyzerEntityDictionary.frequency.desc())
            )
            dict_rows = [
                {"name": name, "frequency": frequency, "aliases": aliases, "entity_type": entity_type}
                for name, frequency, aliases, entity_type in dict_result.all()
            ]
            title_row = await session.execute(
                select(AnalyzerNovel.title).where(AnalyzerNovel.id == novel_id)
            )
            novel_title = title_row.scalar_one_or_none() or ""
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))
    fact_rows = [{"fact_json": fact.model_dump()} for fact in facts
                 if verified_only or chapter_end is None or fact.chapter_id > 0]
    return dict_rows, fact_rows, novel_title


async def _build_merged(novel_id: str, *, chapter_end: int | None = None,
                        verified_only: bool = False) -> tuple[dict[str, str], dict[str, int]]:
    """Build alias map by merging entity_dictionary AND chapter_facts sources.

    Returns ``(alias_map, freq)``. 早退分支必须返回同构的二元组 —— 调用方
    ``map_builder.build_alias_map`` 按元组解包；此处曾 ``return {}``，导致
    新书/未分析书籍调用时 ``ValueError: not enough values to unpack``。
    """
    dict_rows, fact_rows, novel_title = await _load_alias_sources(novel_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))

    if not dict_rows and not fact_rows:
        return {}, {}

    # Concrete anonymous labels refer to the selected chapter's participants,
    # not permanent aliases. Block old automatic aliases and prescan guesses
    # from reviving a merge that a newer source review explicitly separated.
    # Author overrides are still applied afterwards by build_alias_map.
    from src.extraction.local_participants import display_local_name
    from src.extraction.fact_validator import _normalize_char_variants
    local_labels = {_normalize_char_variants(display_local_name(label))
                    for row in fact_rows for value in row["fact_json"].get("local_participants", [])
                    if isinstance(value, dict) for label in [value.get("name"), *(value.get("new_aliases") or [])]
                    if isinstance(label, str)}
    dict_rows = [{**row, "aliases": [alias for alias in row.get("aliases") or []
                                   if not alias or _normalize_char_variants(alias) not in local_labels]}
                 for row in dict_rows if _normalize_char_variants(row["name"]) not in local_labels]

    uf = _UnionFind()
    freq: dict[str, int] = defaultdict(int)
    dict_primary_names: set[str] = set()
    _primary_pair_evidence: dict[tuple[str, str], int] = defaultdict(int)
    _alias_to_dict_primary: dict[str, str] = {}

    def _similar_name_conflict(a: str, b: str) -> bool:
        """Detect structurally similar but distinct names (e.g., 阮小二 vs 阮小七).

        Returns True if the names share a prefix but differ in the last character,
        suggesting they are different characters with parallel naming patterns.
        Also detects prefix-suffix relationships (阮小 vs 阮小二).
        """
        la, lb = len(a), len(b)
        # Same length, same prefix, different last char
        # (阮小二 vs 阮小七, 解珍 vs 解宝)
        if la == lb and la >= 2 and a[:-1] == b[:-1] and a[-1] != b[-1]:
            return True
        # Prefix relationship: shorter is strict prefix of longer
        # (阮小 vs 阮小二 — "阮小" is a truncated form)
        short, long = (a, b) if la < lb else (b, a)
        if len(short) >= 2 and long.startswith(short) and len(long) - len(short) == 1:
            return True
        return False

    def _safe_union(name: str, alias: str, source: str) -> None:
        """Union name and alias with multi-layer conflict detection.

        Blocks merges when:
        0. Names are structurally similar but distinct (阮小二 vs 阮小七)
        1. Both are known primary entities in entity_dictionary
        2. EITHER group is already well-established (size >= 5)
        3. Combined group would exceed _MAX_GROUP_SIZE
        """
        # Layer 0: similar-name conflict — even dict stage can produce bad merges
        # (e.g., prescan LLM incorrectly groups 阮小二/阮小五/阮小七)
        if _similar_name_conflict(name, alias):
            logger.debug(
                "Similar-name conflict (%s): '%s' vs '%s', block merge",
                source, name, alias,
            )
            return

        # Layer 1: both are known primary entities → block in fact stage only.
        # Dictionary stage declares explicit alias groups (e.g., 行者↔孙行者↔大圣),
        # so merging primary entities from the same dict entry is intentional.
        if source != "dict" and name in dict_primary_names and alias in dict_primary_names:
            logger.debug(
                "Both primary entities (%s): '%s' ↔ '%s', skip union",
                source, name, alias,
            )
            return

        # Layer 0.5: Alias disambiguation — block merges when both sides
        # trace to different known primary entities.
        # Catches shared titles ("大刀", "天王", "杨制使", "水军头领") that
        # the LLM assigns as aliases to multiple different characters.
        #
        # v0.71.1 substring exception: allow merge when one name is a strict
        # suffix of the other with length difference 1 (i.e., surname + given
        # name vs given name alone). This fixes the 红楼梦 "贾X" split:
        #   贾宝玉 ⊃ 宝玉, 薛宝钗 ⊃ 宝钗, 贾探春 ⊃ 探春, 贾惜春 ⊃ 惜春, 贾迎春 ⊃ 迎春
        # Prefix relationships (阮小 ⊂ 阮小二) are still blocked upstream by
        # `_similar_name_conflict` (Layer 0).
        if source != "dict":
            name_primary = _alias_to_dict_primary.get(name)
            alias_primary = _alias_to_dict_primary.get(alias)
            if name_primary and alias_primary and name_primary != alias_primary:
                shorter, longer = (
                    (name, alias) if len(name) < len(alias) else (alias, name)
                )
                is_surname_suffix = (
                    len(shorter) >= 2
                    and len(longer) - len(shorter) == 1
                    and longer.endswith(shorter)
                )
                if is_surname_suffix:
                    logger.info(
                        "Substring exception (%s): '%s' ⊂ '%s', allow merge",
                        source, shorter, longer,
                    )
                    # Fall through to normal merge logic
                else:
                    logger.debug(
                        "Alias ownership conflict (%s): '%s' (→%s) vs '%s' (→%s), block",
                        source, name, name_primary, alias, alias_primary,
                    )
                    return

        if alias not in uf.parent:
            uf.union(name, alias)
            return
        alias_root = uf.find(alias)
        name_root = uf.find(name)
        if alias_root == name_root:
            return  # already in same group

        alias_size = uf.group_size(alias)
        name_size = uf.group_size(name)

        # Layer 2: either group already well-established → block (fact stage only).
        # Dictionary-declared aliases are authoritative and should merge even
        # into large groups (e.g., 孙悟空 has 7+ aliases in 西游记).
        # Blocked pairs are tracked in _primary_pair_evidence for deferred
        # merging when sufficient chapter evidence accumulates.
        if source != "dict" and (alias_size >= 5 or name_size >= 5):
            pair = (min(name, alias), max(name, alias))
            _primary_pair_evidence[pair] += 1
            logger.debug(
                "Group conflict (%s): '%s' (group=%d) vs '%s' (group=%d), "
                "deferred to evidence check",
                source, alias, alias_size, name, name_size,
            )
            return

        # Layer 3: combined size exceeds cap → block
        if alias_size + name_size > _MAX_GROUP_SIZE:
            logger.debug(
                "Group cap exceeded (%s): '%s' (%d) + '%s' (%d) > %d",
                source, name, name_size, alias, alias_size, _MAX_GROUP_SIZE,
            )
            return

        uf.union(name, alias)


    ingest_entity_dictionary(dict_rows, uf, freq, dict_primary_names, _alias_to_dict_primary, _safe_union)
    ingest_chapter_facts(fact_rows, uf, freq, dict_primary_names, _alias_to_dict_primary, _primary_pair_evidence, _safe_union,
                        local_labels=local_labels)
    apply_knowledge_prior(novel_title, uf, freq, dict_primary_names, _alias_to_dict_primary)
    merge_deferred_evidence(_primary_pair_evidence, uf, freq)

    aliases = _groups_to_map(uf, freq, dict_primary_names)
    # Global title priors bypass normal ingest safety. They also cannot turn
    # a source-local label back into either side of an automatic identity map.
    aliases = {alias: canonical for alias, canonical in aliases.items()
               if alias not in local_labels and canonical not in local_labels}
    return aliases, dict(freq)
