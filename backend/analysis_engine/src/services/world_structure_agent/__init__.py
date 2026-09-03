"""世界结构 Agent 包:对外导入路径与原单文件模块完全一致。"""
from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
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
