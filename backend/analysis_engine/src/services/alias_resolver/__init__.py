"""Alias 消歧服务：自 alias_resolver.py 纯重构拆分，公共导入路径不变。"""
from .cache import (
    get_alias_conflicts,
    get_detached_aliases,
    get_override_targets,
    invalidate_alias_cache,
)
from .map_builder import build_alias_map

__all__ = [
    "invalidate_alias_cache", "get_detached_aliases", "get_alias_conflicts",
    "get_override_targets", "build_alias_map",
]
