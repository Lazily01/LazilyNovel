"""alias_map 构建编排（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from .cache import _alias_cache
from .cleaning import _remove_cross_character_aliases
from .hotfixes import _apply_known_hotfix_patches
from .merge import _build_merged
from .overrides import _apply_user_overrides

logger = logging.getLogger("src.services.alias_resolver")

async def build_alias_map(novel_id: str) -> dict[str, str]:
    """Build alias -> canonical_name mapping.

    Merges alias information from BOTH sources:
    1. entity_dictionary (pre-scan LLM generated alias groups)
    2. ChapterFact.characters[].new_aliases (per-chapter extraction)

    Both sources are combined via Union-Find to produce comprehensive groups.
    Canonical name rule: the name with highest frequency in the group.
    Returns {alias: canonical, ...}. The canonical name does NOT map to itself.
    """
    if novel_id in _alias_cache:
        return _alias_cache[novel_id]

    alias_map = await _build_merged(novel_id)
    alias_map = _apply_known_hotfix_patches(alias_map)
    # 跨章冲突清洗必须先于用户覆盖：用户手动合并/拆分是最终写入者，
    # 不能被自动清洗静默覆盖（此前清洗在覆盖之后跑，用户编辑会被回滚）
    alias_map = await _remove_cross_character_aliases(novel_id, alias_map)
    alias_map = await _apply_user_overrides(novel_id, alias_map)

    _alias_cache[novel_id] = alias_map
    if alias_map:
        logger.info("Built alias map for novel %s: %d aliases", novel_id, len(alias_map))
    return alias_map
