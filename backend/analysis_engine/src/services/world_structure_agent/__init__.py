"""世界结构 Agent 包:对外导入路径与原单文件模块完全一致。"""
from ._context import (
    TIER_ORDER,
    _NAME_SUFFIX_TIER,
    _get_suffix_rank,
    _find_common_parent,
    _REALM_LAYER_KEYWORDS,
    _CELESTIAL_KEYWORDS,
    _UNDERWORLD_KEYWORDS,
    _INSTANCE_NAME_KEYWORDS,
    _INSTANCE_TYPE_KEYWORDS,
)
from .agent import WorldStructureAgent
