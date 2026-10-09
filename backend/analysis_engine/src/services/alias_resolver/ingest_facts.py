"""章节事实 new_aliases 摄入（自 _build_merged 拆出，逻辑未改）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from src.extraction.fact_validator import _normalize_char_variants

from .safety import _alias_safety_level, _is_unsafe_alias

logger = logging.getLogger("src.services.alias_resolver")

def ingest_chapter_facts(fact_rows, uf, freq, dict_primary_names, alias_to_dict_primary, primary_pair_evidence, safe_union,
                        *, local_labels=frozenset()) -> None:
    # ── Ingest chapter_facts new_aliases ──
    for row in fact_rows:
        data = row["fact_json"]
        for char in data.get("characters", []):
            name = _normalize_char_variants(char.get("name", ""))
            if not name or name in local_labels:
                continue

            # If name is an unsafe generic (大汉, 后生, 和尚, 妖精, etc.):
            # Skip entirely — don't register the name OR its aliases.
            # Rationale: when the LLM extracts a character with a generic
            # name, the alias assignments are unreliable and create false
            # bridges (e.g., "大汉" → ["李大哥", "李俊"] merges two
            # unrelated characters).
            if _is_unsafe_alias(name):
                logger.debug("Skip generic character name: %s (aliases: %s)",
                             name, char.get("new_aliases", []))
                continue

            freq[name] += 1
            uf.find(name)
            # Register character name ownership for conflict detection
            alias_to_dict_primary.setdefault(name, name)

            for raw_alias in char.get("new_aliases", []):
                alias = _normalize_char_variants(raw_alias) if raw_alias else ""
                if alias and alias != name and alias not in local_labels:
                    level = _alias_safety_level(alias)
                    if level < 2:
                        logger.debug("Alias blocked (L%d) from fact: %s → %s", level, name, alias)
                        continue
                    # Track evidence for primary-entity pairs instead of blocking
                    if alias in dict_primary_names and name in dict_primary_names:
                        pair = (min(name, alias), max(name, alias))
                        primary_pair_evidence[pair] += 1
                        continue
                    freq.setdefault(alias, 0)
                    # Track alias ownership for disambiguation (any length, any source)
                    # First character to claim an alias "owns" it — later conflicts are blocked
                    alias_to_dict_primary.setdefault(alias, name)
                    safe_union(name, alias, "fact")
