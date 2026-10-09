"""用户手动合并/拆分覆盖层（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from .cache import _alias_cache_key, _alias_generation, _set_alias_metadata

logger = logging.getLogger("src.services.alias_resolver")

# ── User override layer (manual merge/split) ──────────
#
# Applied AFTER automatic resolution + hotfix patches, so user edits are the
# last writer (D3) and survive rebuilds — every build_alias_map re-applies them
# on top of a freshly computed auto map (FR4/SC2). With no overrides stored this
# is a no-op and the output is byte-identical to the pure-automatic result, so
# the gold-standard baseline is unaffected.


async def _apply_user_overrides(
    novel_id: str, alias_map: dict[str, str], *, chapter_end: int | None = None,
    generation: int | None = None, verified_only: bool = False,
) -> dict[str, str]:
    """Overlay user alias merge/split overrides onto the automatic alias_map.

    Also records, into ``_alias_conflicts[novel_id]``, any alias whose automatic
    resolution now differs from the snapshot captured when the override was
    created — surfaced to the UI as a non-destructive "conflict" marker (FR7).
    The override still wins regardless; the marker is advisory only.
    """
    from src.db import entity_override_store

    if generation is None:
        generation = _alias_generation(novel_id)
    overrides = await entity_override_store.load_overrides(novel_id)
    conflicts: set[str] = set()
    targets: dict[str, set[str]] = {}
    detached: dict[str, set[str]] = {}

    for ov in overrides:
        j = ov.get("override_json") or {}
        snapshot = j.get("auto_snapshot") or {}

        if ov["override_type"] == "alias_merge":
            canon = j.get("canonical")
            if not canon:
                continue
            for member in j.get("members", []):
                # Detect drift vs. the auto result at override-creation time.
                cur_auto = alias_map.get(member, member)
                snap = snapshot.get(member)
                if snap is not None and cur_auto != snap:
                    conflicts.add(member)
                # Force the member onto the user-chosen canonical (D1 lock).
                if member == canon:
                    alias_map.pop(member, None)  # canonical must not map to itself
                else:
                    alias_map[member] = canon
                    targets.setdefault(canon, set()).add(member)
            # Sparse author records may omit the canonical from members. The
            # chosen canonical must still stop resolving to an automatic owner.
            alias_map.pop(canon, None)

        elif ov["override_type"] == "alias_split":
            to = j.get("to")  # None => detach into a new independent entity
            source = j.get("source")
            split_aliases = j.get("aliases", [])
            for alias in split_aliases:
                cur_auto = alias_map.get(alias, alias)
                snap = snapshot.get(alias)
                if snap is not None and cur_auto != snap:
                    conflicts.add(alias)
                if to and to != alias:
                    alias_map[alias] = to
                    targets.setdefault(to, set()).add(alias)
                else:
                    # to is None, or equals the alias itself ("this name is its
                    # own entity") — detach without a self-map (invariant: a
                    # canonical never maps to itself).
                    alias_map.pop(alias, None)
                    targets.setdefault(alias, set()).add(alias)
            # The source entity was also edited (aliases removed) — mark it so
            # its card shows "已修正" and offers undo (FR6), and record the
            # detachment so aggregation drops these aliases from the source.
            if source and split_aliases:
                targets.setdefault(source, set()).update(split_aliases)
                detached.setdefault(source, set()).update(split_aliases)

        elif ov["override_type"] == "entity_rename":
            # Relabel an entity's canonical/display name to a user-typed name.
            # Everything currently resolving to `old` (and old itself) moves to
            # `new`. If `new` already exists as an entity this becomes a merge.
            old = ov["override_key"]
            new = j.get("to")
            if not new or new == old:
                continue
            cur_auto = alias_map.get(old, old)
            snap = snapshot.get(old)
            if snap is not None and cur_auto != snap:
                conflicts.add(old)
            for alias, canon in list(alias_map.items()):
                if canon == old:
                    alias_map[alias] = new
            alias_map[old] = new          # old name becomes an alias of new
            alias_map.pop(new, None)      # new is canonical, must not map to itself
            targets.setdefault(new, set()).add(old)

    _set_alias_metadata(novel_id, _alias_cache_key(novel_id, chapter_end, verified_only=verified_only),
                        conflicts, targets, detached, generation)
    if conflicts:
        logger.info(
            "Alias overrides for novel %s: %d conflict(s) with auto resolution",
            novel_id,
            len(conflicts),
        )
    return alias_map
