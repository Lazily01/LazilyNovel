"""Hallucination-island filter (issue #30).

Root cause: small local LLMs (e.g. qwen3:8b) can leak pretrained knowledge —
writing characters from other well-known novels (e.g. 《凡人修仙传》) into the
extracted facts of the current novel. Those names never literally appear in the
source text, so a grounding check against the original chapters catches them
reliably, without any extra LLM calls.
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
import hashlib
import json
import re
from collections.abc import Iterable


logger = logging.getLogger(__name__)

# Cache identity includes current source, alias content and sourced identities.
_result_cache: dict[tuple, set[str]] = {}
_MAX_RESULT_CACHE = 64

# Names shorter than this cannot be verified reliably (too many spurious
# substring hits), so they are always kept.
MIN_VERIFIABLE_LEN = 2


async def _get_corpus(novel_id: str) -> tuple[int, str]:
    """Concatenate all chapter text of a novel (titles included), cached.

    懒人写作集成版：正文唯一来源是主应用 Postgres 的 chapters 表，
    这里走 main_app_bridge 读取并剥 HTML。
    """
    from src.db import main_app_bridge

    chapters = await main_app_bridge.fetch_chapters(main_app_bridge.story_id_of(novel_id))
    count = len(chapters)
    if count == 0:
        return (0, "")

    corpus = "\n".join(
        main_app_bridge.html_to_plain(ch.get('novel_content'))
        for ch in chapters
    )
    return (count, corpus)


def find_ungrounded_names(
    corpus: str, names_aliases: dict[str, set[str]]
) -> set[str]:
    """Return canonical names with zero textual evidence in the corpus.

    A name is grounded when the canonical name OR any of its aliases (length
    >= MIN_VERIFIABLE_LEN) appears literally in the corpus. Names whose every
    candidate is shorter than MIN_VERIFIABLE_LEN are kept (unverifiable).
    """
    ungrounded: set[str] = set()
    for canonical, aliases in names_aliases.items():
        candidates = {canonical, *aliases}
        verifiable = [n for n in candidates if len(n) >= MIN_VERIFIABLE_LEN]
        if not verifiable:
            continue
        if not any(n in corpus for n in verifiable):
            ungrounded.add(canonical)
    return ungrounded


async def get_ungrounded_persons(
    novel_id: str,
    person_names: Iterable[str],
    alias_map: dict[str, str],
) -> set[str]:
    """Find person entities that never literally appear in the novel text.

    Grounding is checked against the FULL book (not the analyzed range) so a
    real character mentioned only in later chapters is never filtered out.
    """
    names = set(person_names)
    if not names:
        return set()

    count, corpus = await _get_corpus(novel_id)
    if not corpus:
        return set()

    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts
    supported = set()
    for fact in await _load_chapter_facts(novel_id):
        if not fact.source_digest:
            continue
        for name in names:
            match = re.fullmatch(r"(.+)的(父亲|母亲|爸爸|妈妈|继父|继母|哥哥|姐姐|弟弟|妹妹|妻子|丈夫|爷爷|奶奶|祖父|祖母|叔叔|舅舅|姨妈|姑姑)", name)
            if match and any(
                {relationship.person_a, relationship.person_b} == {name, match[1]}
                and relationship.evidence.strip() and relationship.evidence.strip() in corpus
                for relationship in fact.relationships
            ):
                supported.add(name)
    cache_key = (novel_id, hashlib.sha256(corpus.encode()).hexdigest(),
                 tuple(sorted(names)), tuple(sorted(alias_map.items())), tuple(sorted(supported)))
    cached = _result_cache.get(cache_key)
    if cached is not None:
        return set(cached)

    names_aliases: dict[str, set[str]] = {name: set() for name in names}
    for alias, canonical in alias_map.items():
        if canonical in names_aliases:
            names_aliases[canonical].add(alias)

    ungrounded = find_ungrounded_names(corpus, names_aliases) - supported
    if ungrounded:
        logger.info(
            "novel %s: filtered %d ungrounded person entities (issue #30): %s",
            novel_id,
            len(ungrounded),
            sorted(ungrounded),
        )

    if len(_result_cache) >= _MAX_RESULT_CACHE:
        _result_cache.pop(next(iter(_result_cache)))
    _result_cache[cache_key] = set(ungrounded)
    return ungrounded


def invalidate_cache(novel_id: str) -> None:
    """Drop cached corpus/results for a novel (e.g. after re-import)."""
    for key in [k for k in _result_cache if k[0] == novel_id]:
        _result_cache.pop(key, None)
