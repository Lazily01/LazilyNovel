"""实体词典两趟摄入（自 _build_merged 拆出，逻辑未改）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from src.extraction.fact_validator import _normalize_char_variants

from .safety import _alias_safety_level

logger = logging.getLogger("src.services.alias_resolver")

_DEICTIC_OR_ROLE_NO_OVERRIDE = frozenset({
    "那个人", "这个人", "那人", "这人", "那个", "这个", "有人",
    "对方", "众人", "大家", "他们", "她们", "我们", "你们",
    "队长", "医生", "老师", "老板", "经理", "护士",
})


def ingest_entity_dictionary(dict_rows, uf, freq, dict_primary_names, alias_to_dict_primary, safe_union) -> None:
    # ── Ingest entity_dictionary ──
    # First pass: collect all primary entity names for conflict detection.
    # Entity dictionary entries (from pre-scan) override the generic blocklist:
    # if the pre-scan LLM identified "三叔" as a specific person entity, it should
    # be treated as a named character, not a generic kinship term.
    #
    # v0.71.1: unknown-type entries are NO LONGER unconditionally skipped.
    # High-frequency unknown entries (e.g. "齐天大圣" freq=102 in 西游记) still
    # need their aliases rescued, even if we don't promote them to primaries.
    _UNKNOWN_RESCUE_MIN_FREQ = 30
    for row in dict_rows:
        entity_type = row["entity_type"] or "unknown"
        frequency = row["frequency"] or 0
        if entity_type not in {"person", "unknown"} or (entity_type == "unknown" and frequency < _UNKNOWN_RESCUE_MIN_FREQ):
            continue
        name = _normalize_char_variants(row["name"])
        level = _alias_safety_level(name)
        # Only promote to primary if type is person AND name is safe.
        # unknown-type entries pass through to the rescue branch below
        # (they union their aliases but don't become primaries themselves).
        if entity_type == "unknown":
            continue  # first pass: skip unknown, handled in second pass rescue
        if level >= 2:
            dict_primary_names.add(name)
        elif (
            level == 0
            and entity_type == "person"
            and frequency >= 10
            and "的" not in name
            and name not in _DEICTIC_OR_ROLE_NO_OVERRIDE
        ):
            # Pre-scan identified this as a high-frequency person entity — override
            # the generic blocklist. E.g., "三叔" in 凡人修仙传 is a specific character,
            # while pure deictics/roles/possessives ("那个人", "二乐的队长") stay blocked.
            dict_primary_names.add(name)
            logger.info("Dict override for blocked name '%s' (freq=%d, type=%s)",
                        name, frequency, entity_type)

    # Second pass: build Union-Find groups
    for row in dict_rows:
        entity_type = row["entity_type"] or "unknown"
        frequency = row["frequency"] or 0
        # v0.71.1: allow unknown-type entries through if freq is high enough,
        # so their alias groups (e.g. 齐天大圣 → {齐天大圣, 大圣, 猴王, 老孙})
        # get rescued via the blocked-name branch below.
        if entity_type not in {"person", "unknown"} or (entity_type == "unknown" and frequency < _UNKNOWN_RESCUE_MIN_FREQ):
            continue

        name = _normalize_char_variants(row["name"])
        frequency = row["frequency"] or 0
        aliases: list[str] = row["aliases"] or []

        # If name is a generic/contextual term (妖精, 那怪, 父王, 公主, etc.):
        # Don't register it as a UF node, but rescue its safe aliases by
        # union-ing them together. This preserves alias chains like
        # "太子" → {"哪吒", "三太子"} → group {"哪吒", "三太子"} without
        # using the blocked name as a bridge node.
        if name not in dict_primary_names:
            safe_aliases = [a for a in aliases
                            if a and a != name and _alias_safety_level(a) >= 2]
            if len(safe_aliases) >= 2:
                first = safe_aliases[0]
                freq.setdefault(first, 0)
                uf.find(first)
                for other in safe_aliases[1:]:
                    freq.setdefault(other, 0)
                    safe_union(first, other, "dict")
                logger.debug(
                    "Rescued %d aliases from blocked name '%s': %s",
                    len(safe_aliases), name, safe_aliases,
                )
            continue

        freq[name] = max(freq.get(name, 0), frequency)
        uf.find(name)  # ensure registered
        alias_to_dict_primary[name] = name  # primary maps to itself

        for raw_alias in aliases:
            alias = _normalize_char_variants(raw_alias) if raw_alias else ""
            if alias and alias != name:
                level = _alias_safety_level(alias)
                if level < 2:
                    logger.debug("Alias blocked (L%d) from dict: %s → %s", level, name, alias)
                    continue
                freq[alias] = max(freq.get(alias, 0), 0)
                alias_to_dict_primary.setdefault(alias, name)  # track which primary this alias belongs to
                safe_union(name, alias, "dict")
