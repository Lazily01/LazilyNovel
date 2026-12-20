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


def build_item_alias_map(facts) -> dict[str, str]:
    """推断安全、唯一的道具简称映射（如第1章出现「旧手表」，第4章简称「手表」→合并回「旧手表」）。

    防误并守卫：
    1) 同章并存不合并（例如第1章同时出现「车票」新物与「旧车票」旧物，保持两件实物独立）；
    2) 存在两个及以上带不同修饰词的同类物品（如「旧车票」与「新车票」），绝不合并；
    3) 前缀含「的」（如「林澈的手表」区分归属），绝不合并。
    """
    names: set[str] = set()
    chapters_by_name: dict[str, set[int]] = {}
    first_ch_by_name: dict[str, int] = {}
    for fact in facts or ():
        ch = getattr(fact, "chapter_id", 0) or 0
        if ch <= 0:
            continue
        for ie in getattr(fact, "item_events", ()) or ():
            name = (getattr(ie, "item_name", "") or "").strip()
            if len(name) >= 2:
                names.add(name)
                chapters_by_name.setdefault(name, set()).add(ch)
                if name not in first_ch_by_name or ch < first_ch_by_name[name]:
                    first_ch_by_name[name] = ch

    mapping: dict[str, str] = {}
    for short_name in sorted(names):
        longer_matches = [
            cand for cand in names
            if len(cand) > len(short_name)
            and cand.endswith(short_name)
            and 1 <= len(cand) - len(short_name) <= 3
            and "的" not in cand[:-len(short_name)]
        ]
        if len(longer_matches) != 1:
            continue
        cand = longer_matches[0]
        # 同章同时作为两条独立道具记录出现，说明文本刻意区分了同名两物（如「车票」vs「旧车票」）
        if chapters_by_name.get(short_name, set()) & chapters_by_name.get(cand, set()):
            continue
        # 长称呼应早于或同于简称出现（先确立「旧手表」，后文才简称为「手表」）
        if first_ch_by_name.get(cand, 999999) > first_ch_by_name.get(short_name, 0):
            continue
        mapping[short_name] = cand
    return mapping
