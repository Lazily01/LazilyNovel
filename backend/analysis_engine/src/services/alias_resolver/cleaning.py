"""跨章别名冲突清洗（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

logger = logging.getLogger("src.services.alias_resolver")

async def _remove_cross_character_aliases(
    novel_id: str, alias_map: dict[str, str],
    *, chapter_end: int | None = None, verified_only: bool = False,
) -> dict[str, str]:
    """跨章别名冲突清洗（斗破审查 P5，通用确定性规则）。

    若某别名 X 同时是全书独立高频人物名（出现≥5章），则 X 不能作为
    任何其他人的别名——LLM 常把后期才独立成型的角色早期塞进主角别名
    （萧炎的新_aliases 里有"药老/云宗主"，二者都是独立角色）。
    """
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))
    name_freq: dict[str, int] = {}
    for fact in facts:
        for ch in fact.characters:
            name = ch.name
            if name:
                name_freq[name] = name_freq.get(name, 0) + 1

    independent = {n for n, c in name_freq.items() if c >= 5}
    removed = []
    for alias, canonical in list(alias_map.items()):
        if alias in independent and alias != canonical:
            # 别名与独立人物同名且指向他人 → 该映射错误，移除
            removed.append((alias, canonical))
            del alias_map[alias]
    if removed:
        logger.info("Removed cross-character aliases for %s: %s", novel_id, removed[:5])
    return alias_map
