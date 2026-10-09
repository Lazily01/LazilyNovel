"""模块级别名缓存与用户覆盖状态读取（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
import threading

logger = logging.getLogger("src.services.alias_resolver")

# ── Module-level cache ────────────────────────────

_AliasCacheKey = str | tuple[str, int] | tuple[str, int | None, bool]
_alias_cache: dict[_AliasCacheKey, dict[str, str]] = {}
_alias_source_signatures: dict[_AliasCacheKey, str] = {}
# novel_id -> set of aliases whose user override conflicts with the current
# automatic resolution (FR7: new chapters changed what the auto map would do).
_alias_conflicts: dict[_AliasCacheKey, set[str]] = {}
# novel_id -> {canonical: {aliases attributed to it by a user override}} — used
# to mark profiles/graph nodes as "edited" (FR6).
_alias_override_targets: dict[_AliasCacheKey, dict[str, set[str]]] = {}
# novel_id -> {source: {aliases the user split AWAY from it}} — so aggregation
# stops listing them under the source even when they detached to a new entity
# (alias_map alone can't express "removed from X" for to=None splits).
_alias_detached: dict[_AliasCacheKey, dict[str, set[str]]] = {}
_alias_generations: dict[str, int] = {}
_alias_lock = threading.Lock()
_MAX_ALIAS_CACHE = 500


def _alias_cache_key(novel_id: str, chapter_end: int | None = None, *, verified_only: bool = False) -> _AliasCacheKey:
    if verified_only:
        return novel_id, chapter_end, True
    return novel_id if chapter_end is None else (novel_id, chapter_end)


def _alias_generation(novel_id: str) -> int:
    with _alias_lock:
        return _alias_generations.get(novel_id, 0)


def _get_alias_map(key: _AliasCacheKey, *, source_signature: str | None = None) -> dict[str, str] | None:
    with _alias_lock:
        if source_signature is not None and _alias_source_signatures.get(key) != source_signature:
            return None
        return _alias_cache.get(key)


def _set_alias_map(novel_id: str, key: _AliasCacheKey, alias_map: dict[str, str], generation: int,
                   *, source_signature: str | None = None) -> None:
    with _alias_lock:
        if generation != _alias_generations.get(novel_id, 0):
            return
        _alias_cache[key] = alias_map
        if source_signature is not None:
            _alias_source_signatures[key] = source_signature
        else:
            _alias_source_signatures.pop(key, None)
        while len(_alias_cache) > _MAX_ALIAS_CACHE:
            oldest = next(iter(_alias_cache))
            for cache in (_alias_cache, _alias_source_signatures, _alias_conflicts, _alias_override_targets, _alias_detached):
                cache.pop(oldest, None)


def _set_alias_metadata(
    novel_id: str, key: _AliasCacheKey, conflicts: set[str], targets: dict[str, set[str]],
    detached: dict[str, set[str]], generation: int,
) -> None:
    with _alias_lock:
        if generation != _alias_generations.get(novel_id, 0):
            return
        _alias_conflicts[key] = conflicts
        _alias_override_targets[key] = targets
        _alias_detached[key] = detached


def invalidate_alias_cache(novel_id: str) -> None:
    """Clear cached alias map for a novel (call after prescan or analysis completes)."""
    with _alias_lock:
        _alias_generations[novel_id] = _alias_generations.get(novel_id, 0) + 1
        for cache in (_alias_cache, _alias_source_signatures, _alias_conflicts, _alias_override_targets, _alias_detached):
            for key in list(cache):
                if key == novel_id or isinstance(key, tuple) and key[0] == novel_id:
                    cache.pop(key, None)


def get_detached_aliases(novel_id: str, *, chapter_end: int | None = None,
                         verified_only: bool = False) -> dict[str, set[str]]:
    """{source: aliases the user split away from it}. Reflects current overrides
    once build_alias_map has run for the novel."""
    return _alias_detached.get(_alias_cache_key(novel_id, chapter_end, verified_only=verified_only), {})


def get_alias_conflicts(novel_id: str, *, chapter_end: int | None = None, verified_only: bool = False) -> set[str]:
    """Aliases whose user override conflicts with the current auto resolution.

    Populated as a side effect of build_alias_map → _apply_user_overrides.
    Returns an empty set if the map has not been built or there are no conflicts.
    """
    return _alias_conflicts.get(_alias_cache_key(novel_id, chapter_end, verified_only=verified_only), set())


async def get_override_targets(novel_id: str, *, chapter_end: int | None = None,
                               verified_only: bool = False) -> dict[str, set[str]]:
    """{canonical: {aliases attributed to it by a user override}} for a novel.

    Ensures the alias map (and thus override application) has been built first,
    so callers can rely on the result reflecting current overrides.
    """
    from .map_builder import build_alias_map
    await build_alias_map(novel_id, chapter_end=chapter_end, verified_only=verified_only)
    return _alias_override_targets.get(_alias_cache_key(novel_id, chapter_end, verified_only=verified_only), {})
