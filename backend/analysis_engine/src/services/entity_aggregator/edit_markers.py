"""用户覆盖的编辑/冲突标记（自 entity_aggregator 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from typing import Any


async def _apply_edit_markers(profile: Any, novel_id: str, *, chapter_end: int | None = None) -> Any:
    """Stamp edit_status/conflict (and per-alias `edited`) from user overrides.

    A profile is "edited" when a user override attributed any alias to this
    entity's canonical name; it is in "conflict" when the automatic resolution
    of one of those aliases (or the entity itself) has since drifted (FR6/FR7).
    No-op when the entity has no overrides → unedited profiles are unchanged.
    """
    from src.services.alias_resolver import get_alias_conflicts, get_override_targets

    targets = await get_override_targets(novel_id, chapter_end=chapter_end)
    edited_aliases = targets.get(profile.name, set())
    if not edited_aliases:
        return profile

    profile.edit_status = "edited"
    aliases = getattr(profile, "aliases", None)
    if aliases:
        for ae in aliases:
            if ae.name in edited_aliases:
                ae.edited = True
    conflicts = get_alias_conflicts(novel_id, chapter_end=chapter_end)
    if conflicts & (edited_aliases | {profile.name}):
        profile.conflict = True
    return profile

