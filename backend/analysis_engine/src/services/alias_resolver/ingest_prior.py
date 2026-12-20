"""知识先验合并 + 强证据延迟合并（自 _build_merged 拆出，逻辑未改）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

logger = logging.getLogger("src.services.alias_resolver")

_MIN_CHAPTER_EVIDENCE = 3


def apply_knowledge_prior(novel_title, uf, freq, dict_primary_names, alias_to_dict_primary) -> None:
    # v0.71.1 knowledge prior merge — authoritative alias groups for well-known
    # classical novels (西游记/红楼梦/水浒传/三国演义). Bypasses all Union-Find
    # safety layers because these groups are curated by hand. Fixes cases where
    # Pre-scan LLM creates SEPARATE primary entries for the same character that
    # never share an alias (e.g. 孙悟空 / 石猴 / 猴精 in 西游记).
    #
    # Proactively adds ALL group members to UF, even names that would normally
    # be filtered as unsafe (e.g. "观音菩萨" ends with title suffix 菩萨; "薛姨妈"
    # ends with tail blocklist 姨妈). For these classical novels they are the
    # canonical forms used throughout the text.
    from src.services.person_knowledge_prior import get_person_priors
    priors = get_person_priors(novel_title)
    if priors:
        prior_merges = 0
        for group in priors:
            if len(group) < 2:
                continue
            anchor = group[0]
            freq.setdefault(anchor, 0)
            uf.find(anchor)  # force-register anchor
            # Also register anchor as its own dict_primary so canonical
            # selection trusts it.
            dict_primary_names.add(anchor)
            alias_to_dict_primary.setdefault(anchor, anchor)
            for other in group[1:]:
                freq.setdefault(other, 0)
                uf.find(other)
                if uf.find(anchor) != uf.find(other):
                    uf.union(anchor, other)
                    prior_merges += 1
                # Register alias ownership pointing to anchor
                alias_to_dict_primary[other] = anchor
        logger.info(
            "Knowledge prior (%s): merged %d alias pairs across %d groups",
            novel_title, prior_merges, len(priors),
        )




def merge_deferred_evidence(primary_pair_evidence, uf, freq) -> None:
    # Second pass: merge deferred pairs with strong chapter evidence.
    # Direct uf.union() bypasses all layers — the chapter evidence threshold
    # is sufficient quality control. Sort by evidence count (descending) so
    # the strongest pairs merge first and establish canonical names early.
    for (a, b), count in sorted(
        primary_pair_evidence.items(), key=lambda x: -x[1]
    ):
        if count >= _MIN_CHAPTER_EVIDENCE:
            a_root = uf.find(a) if a in uf.parent else a
            b_root = uf.find(b) if b in uf.parent else b
            if a_root == b_root:
                continue  # already merged
            combined = uf.group_size(a) + uf.group_size(b)
            if combined > 50:  # generous cap for evidence-backed merges
                logger.debug(
                    "Evidence merge skipped (combined=%d > 50): '%s' ↔ '%s'",
                    combined, a, b,
                )
                continue
            logger.info(
                "Evidence merge (evidence=%d chapters): '%s' ↔ '%s'",
                count, a, b,
            )
            freq.setdefault(a, 0)
            freq.setdefault(b, 0)
            uf.find(a)  # ensure registered
            uf.find(b)
            uf.union(a, b)

