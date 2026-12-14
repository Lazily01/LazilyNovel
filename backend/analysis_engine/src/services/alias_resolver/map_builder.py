"""alias_map 构建编排（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from .cache import _alias_cache_key, _alias_generation, _get_alias_map, _set_alias_map, invalidate_alias_cache
from .cleaning import _remove_cross_character_aliases
from .hotfixes import _apply_known_hotfix_patches
from .merge import _build_merged
from .overrides import _apply_user_overrides
from .source_versions import alias_source_signature

logger = logging.getLogger("src.services.alias_resolver")


def _apply_deterministic_rules(alias_map: dict[str, str], freq: dict[str, int]) -> dict[str, str]:
    """确定性别名规则（LLM-free，保守）。

    1) 视角前缀归一：第一人称叙事里的「我爷爷/我四叔」→「爷爷/四叔」。
       条件：去掉「我」后的名字是已知实体，且两者不属于不同的平行命名。
    2) 姓氏简称：同书同时出现「X」与「姓X」（X≥2字），且「姓X」频率明显
       更高、且「X」不是任何其它实体的全名时，把「X」并到「姓X」
       （如 二乐→许二乐、三乐→许三乐）。
    3) 近似名（编辑距离1）：不自动合并——同姓平行命名（许一乐/许二乐）
       风险太高，仅日志提示，留给人工/LLM复核。
    """
    out = dict(alias_map)
    names = set(out) | set(out.values()) | {k for k, v in freq.items() if v > 0}
    total_freq = sum(freq.values()) or 1

    # 规则 1：我X → X
    for n in sorted(names, key=lambda x: freq.get(x, 0), reverse=True):
        if len(n) > 1 and n.startswith("我"):
            base = n[1:]
            if base in names and base != n:
                out[n] = base

    # 规则 2：姓氏简称（X → 姓X / 复姓X）
    from src.services.name_authority import COMPOUND_SURNAMES, _COMMON_SURNAMES_FOR_MS, is_nickname_or_title

    for n in sorted(names, key=len, reverse=True):
        if len(n) != 2 or freq.get(n, 0) * 3 >= total_freq:
            continue  # 高频或非 2 字简称不并
        candidates = [
            m for m in names
            if m.endswith(n) and m != n and not is_nickname_or_title(m)
            and (
                (len(m) == 3 and m[0] in _COMMON_SURNAMES_FOR_MS)
                or (len(m) == 4 and m[:2] in COMPOUND_SURNAMES)
            )
        ]
        if len(candidates) != 1:
            continue  # 多个「姓X」歧义 / 无全名形态
        full = candidates[0]
        if out.get(full) == n:
            continue  # 已建立反向映射（全名是简称的别名），跳过
        if freq.get(full, 0) >= 1 and freq.get(n, 0) < freq.get(full, 0) * 10:
            out[n] = full
            logger.info("别名规则(姓氏简称): %s → %s", n, full)

    # 规则 3：译名全名首段简称（如 克莱恩 → 克莱恩·莫雷蒂，仅在唯一无歧义时合并）
    dot_fulls = [
        m for m in names
        if "·" in m and not is_nickname_or_title(m) and freq.get(m, 0) >= 1
    ]
    for short in sorted(names, key=len):
        if not (2 <= len(short) <= 5) or "·" in short or is_nickname_or_title(short):
            continue
        if freq.get(short, 0) * 3 >= total_freq:
            continue
        matches = [m for m in dot_fulls if m.split("·", 1)[0] == short]
        if len(matches) != 1:
            continue
        full = matches[0]
        if out.get(full) == short:
            continue
        if freq.get(short, 0) < freq.get(full, 0) * 10:
            out[short] = full
            logger.info("别名规则(译名首段): %s → %s", short, full)

    return out


async def build_alias_map(novel_id: str, *, chapter_end: int | None = None,
                          verified_only: bool = False) -> dict[str, str]:
    """Build alias -> canonical_name mapping.

    Merges alias information from BOTH sources:
    1. entity_dictionary (pre-scan LLM generated alias groups)
    2. ChapterFact.characters[].new_aliases (per-chapter extraction)

    Both sources are combined via Union-Find to produce comprehensive groups.
    Canonical name rule: the name with highest frequency in the group.
    Returns {alias: canonical, ...}. The canonical name does NOT map to itself.
    Verified mode uses reviewed source identities and author declarations only.
    """
    key = _alias_cache_key(novel_id, chapter_end, verified_only=verified_only)
    async def signature():
        try:
            return await alias_source_signature(novel_id, chapter_end=chapter_end, verified_only=verified_only)
        except Exception as error:
            # Without a current signature, rebuild from the actual source;
            # never silently serve a cache whose source could have changed.
            logger.debug("Alias source signature unavailable: %s", type(error).__name__)
            return None
    source_signature = await signature()
    cached = _get_alias_map(key, source_signature=source_signature) if source_signature is not None else None
    if cached is not None:
        return cached
    if _get_alias_map(key) is not None:
        invalidate_alias_cache(novel_id)
    generation = _alias_generation(novel_id)

    mode = {"verified_only": True} if verified_only else {}
    alias_map, freq = await _build_merged(novel_id, chapter_end=chapter_end, **mode)
    if not verified_only:
        alias_map = _apply_known_hotfix_patches(alias_map)
        alias_map = _apply_deterministic_rules(alias_map, freq)
    # 跨章冲突清洗必须先于用户覆盖：用户手动合并/拆分是最终写入者，
    # 不能被自动清洗静默覆盖（此前清洗在覆盖之后跑，用户编辑会被回滚）
    alias_map = await _remove_cross_character_aliases(novel_id, alias_map, chapter_end=chapter_end, **mode)
    alias_map = await _apply_user_overrides(novel_id, alias_map, chapter_end=chapter_end, generation=generation, **mode)

    after_signature = await signature() if source_signature is not None else None
    if source_signature is not None and source_signature == after_signature:
        _set_alias_map(novel_id, key, alias_map, generation, source_signature=source_signature)
    elif source_signature is not None:
        invalidate_alias_cache(novel_id)
        # A source changed during the build. An empty alias projection is safer
        # than attributing the caller's current name to an obsolete identity.
        return {}
    if alias_map:
        logger.info("Built alias map for novel %s: %d aliases", novel_id, len(alias_map))
    return alias_map
