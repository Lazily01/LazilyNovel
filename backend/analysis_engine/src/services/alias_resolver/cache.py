"""模块级别名缓存与用户覆盖状态读取（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

logger = logging.getLogger("src.services.alias_resolver")

# ── Module-level cache ────────────────────────────

_alias_cache: dict[str, dict[str, str]] = {}  # novel_id -> alias_map
# novel_id -> set of aliases whose user override conflicts with the current
# automatic resolution (FR7: new chapters changed what the auto map would do).
_alias_conflicts: dict[str, set[str]] = {}
# novel_id -> {canonical: {aliases attributed to it by a user override}} — used
# to mark profiles/graph nodes as "edited" (FR6).
_alias_override_targets: dict[str, dict[str, set[str]]] = {}
# novel_id -> {source: {aliases the user split AWAY from it}} — so aggregation
# stops listing them under the source even when they detached to a new entity
# (alias_map alone can't express "removed from X" for to=None splits).
_alias_detached: dict[str, dict[str, set[str]]] = {}


def invalidate_alias_cache(novel_id: str) -> None:
    """Clear cached alias map for a novel (call after prescan or analysis completes)."""
    _alias_cache.pop(novel_id, None)
    _alias_conflicts.pop(novel_id, None)
    _alias_override_targets.pop(novel_id, None)
    _alias_detached.pop(novel_id, None)


def get_detached_aliases(novel_id: str) -> dict[str, set[str]]:
    """{source: aliases the user split away from it}. Reflects current overrides
    once build_alias_map has run for the novel."""
    return _alias_detached.get(novel_id, {})


def get_alias_conflicts(novel_id: str) -> set[str]:
    """Aliases whose user override conflicts with the current auto resolution.

    Populated as a side effect of build_alias_map → _apply_user_overrides.
    Returns an empty set if the map has not been built or there are no conflicts.
    """
    return _alias_conflicts.get(novel_id, set())


async def get_override_targets(novel_id: str) -> dict[str, set[str]]:
    """{canonical: {aliases attributed to it by a user override}} for a novel.

    Ensures the alias map (and thus override application) has been built first,
    so callers can rely on the result reflecting current overrides.
    """
    from .map_builder import build_alias_map
    await build_alias_map(novel_id)
    return _alias_override_targets.get(novel_id, {})


