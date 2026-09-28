"""实体档案 LRU 缓存与失效（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from typing import Any


# ── Cache ─────────────────────────────────────────

logger = logging.getLogger(__name__)

_cache: dict[tuple[str, str, str] | tuple[str, str, str, int | None], Any] = {}
_cache_order: list[tuple[str, str, str] | tuple[str, str, str, int | None]] = []
_MAX_CACHE = 500


def _cache_get(key: tuple[str, str, str] | tuple[str, str, str, int | None]) -> Any | None:
    return _cache.get(key)


def _cache_set(key: tuple[str, str, str] | tuple[str, str, str, int | None], value: Any) -> None:
    if key in _cache:
        return
    _cache[key] = value
    _cache_order.append(key)
    while len(_cache_order) > _MAX_CACHE:
        old = _cache_order.pop(0)
        _cache.pop(old, None)


def invalidate_cache(novel_id: str) -> None:
    """Invalidate all cached profiles and alias map for a novel."""
    from src.services.alias_resolver import invalidate_alias_cache
    from src.services.hallucination_filter import invalidate_cache as invalidate_hallucination_cache

    keys_to_remove = [k for k in _cache if k[0] == novel_id]
    for k in keys_to_remove:
        _cache.pop(k, None)
    _cache_order[:] = [k for k in _cache_order if k[0] != novel_id]
    invalidate_alias_cache(novel_id)
    # 补全失效链路：组织别名与伏笔聚合缓存也随实体缓存一起失效
    # （用户改实体/组织数据后，org_alias 映射与伏笔列表必须重算）
    try:
        from src.services.org_alias_resolver import invalidate_org_alias_cache
        invalidate_org_alias_cache(novel_id)
    except Exception:
        pass
    try:
        from src.services.foreshadowing_service import invalidate_fs_cache
        invalidate_fs_cache(novel_id)
    except Exception:
        pass
    invalidate_hallucination_cache(novel_id)

