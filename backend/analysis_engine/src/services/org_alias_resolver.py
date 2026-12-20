"""组织名别名归一（通用）：译名变体/错别字合并。

斗破实测：米特尔拍卖场=特米尔家族=米特尔家族（同一家族）、
万药斋/万药吧（错别字）。org_events 没有别名字段，LLM 每章可能
换写法 → 聚合层用字面相似度归并变体到高频 canonical 名。

规则（谨慎，避免误合并父子组织）：
- 完全相同 → 合并（频次投票）
- 编辑距离极小（SequenceMatcher≥0.8 且长度差≤1）→ 合并
  （万药斋↔万药吧、米特尔↔特米尔）
- 包含关系 → 不合并（风雷阁⊂风雷北阁是总阁与分阁，合法父子组织）
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from difflib import SequenceMatcher

from src.db.chapter_fact_store import get_all_chapter_facts

logger = logging.getLogger(__name__)

_org_alias_cache: dict[str, dict[str, str]] = {}


def invalidate_org_alias_cache(novel_id: str) -> None:
    _org_alias_cache.pop(novel_id, None)


# 插入方位字的派生组织（风雷阁→风雷北阁=分阁）不是译名变体。
_DIRECTION_CHARS = frozenset("北南东西中上下内外前后")


def _similar_variant(a: str, b: str) -> bool:
    """译名变体/错别字判定：字面高度相似且长度接近。

    排除两类"相似但不同组织"：
    - 包含关系（风雷阁 ⊂ 风雷北阁 是总阁与分阁）
    - 长度差1且差字是方位字（X vs 北X/南X = 派生组织）
    """
    if a == b:
        return True
    if min(len(a), len(b)) < 2:
        return False
    # 包含关系（父子组织）不合并
    if a in b or b in a:
        return False
    if abs(len(a) - len(b)) == 1:
        long = a if len(a) > len(b) else b
        short = b if len(a) > len(b) else a
        # 差字集合：long 去掉 short 的字符后剩下的
        diff = set(long)
        for c in short:
            diff.discard(c)
        if diff & _DIRECTION_CHARS:
            return False
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        # 同长度：差1字=错别字（万药斋/万药吧）；差2字且同字符集=换位（米特尔/特米尔）。
        # 仅对 ≥3 字名生效：2 字组织名（X家/X门/X宗）差1字是不同家族（萧家/赫家/罗家/韩家）。
        diff = sum(1 for x, y in zip(a, b) if x != y)
        if diff == 1 and len(a) >= 3:
            return True
        if diff == 2 and len(a) >= 4 and sorted(a) == sorted(b):
            return True
    return SequenceMatcher(None, a, b).ratio() >= 0.8


async def build_org_alias_map(novel_id: str) -> dict[str, str]:
    """组织名变体 → canonical（频次最高者）。无变体时返回空 map。"""
    if novel_id in _org_alias_cache:
        return _org_alias_cache[novel_id]

    facts = await get_all_chapter_facts(novel_id)
    freq: dict[str, int] = {}
    for row in facts:
        for oe in (row.get("fact") or {}).get("org_events", []):
            name = (oe.get("org_name") or "").strip()
            if name:
                freq[name] = freq.get(name, 0) + 1
    if not freq:
        _org_alias_cache[novel_id] = {}
        return {}

    names = sorted(freq.keys())
    canonical_of: dict[str, str] = {}
    for name in names:
        canonical_of[name] = name

    # 归并到更高频、无“的”且更简洁的变体（单向配对防等频互覆）
    def _rank_key(n: str) -> tuple[int, int, int, str]:
        return (freq[n], 0 if "的" in n else 1, -len(n), n)

    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if _similar_variant(a, b):
                winner = a if _rank_key(a) >= _rank_key(b) else b
                loser = b if winner == a else a
                canonical_of[loser] = winner

    # 传递闭包：把链式变体都指向最终 canonical
    def _root(x: str) -> str:
        seen = set()
        while canonical_of.get(x) != x and x not in seen:
            seen.add(x)
            x = canonical_of[x]
        return x

    alias_map: dict[str, str] = {}
    for name in names:
        root = _root(name)
        if root != name:
            alias_map[name] = root

    if alias_map:
        logger.info("Org alias map for %s: %s", novel_id, alias_map)
    _org_alias_cache[novel_id] = alias_map
    return alias_map
