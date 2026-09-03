"""中文别名索引加载（自 geo_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from pathlib import Path

from .helpers import _haversine_km

logger = logging.getLogger("src.services.geo_resolver")

# ── Chinese alternate name index (from zh_geonames.tsv) ──
# Lazy-loaded by _load_zh_alias_index(). Only used with "world" dataset.
# Format: {zh_name: [(lat, lng, pop, feature_code, country_code, geonameid), ...]}
_zh_alias_index: dict[str, list[tuple[float, float, int, str, str, int]]] | None = None
_ZH_GEONAMES_TSV = Path(__file__).resolve().parent.parent.parent.parent / "data" / "zh_geonames.tsv"


# ── Chinese alternate name index ─────────────────────────


def _load_zh_alias_index() -> dict[str, list[tuple[float, float, int, str, str, int]]]:
    """Lazy-load zh_geonames.tsv into an in-memory lookup dict.

    TSV format (no header): zh_name \\t lat \\t lng \\t pop \\t feature_code \\t country_code \\t geonameid
    Same zh_name can map to multiple geonames entries (e.g., 孟菲斯 → Memphis TN + Memphis FL).
    Entries per name are sorted by population descending (done at build time).

    Returns {zh_name: [(lat, lng, pop, feature_code, country_code, geonameid), ...]}.
    """
    global _zh_alias_index
    if _zh_alias_index is not None:
        return _zh_alias_index

    if not _ZH_GEONAMES_TSV.exists():
        logger.warning("zh_geonames.tsv not found at %s — Chinese alias lookup disabled", _ZH_GEONAMES_TSV)
        _zh_alias_index = {}
        return _zh_alias_index

    index: dict[str, list[tuple[float, float, int, str, str, int]]] = {}
    count = 0
    with open(_ZH_GEONAMES_TSV, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 7:
                continue
            try:
                zh_name = parts[0]
                lat = float(parts[1])
                lng = float(parts[2])
                pop = int(parts[3])
                feat = parts[4]
                cc = parts[5]
                gid = int(parts[6])
            except (ValueError, IndexError):
                continue
            index.setdefault(zh_name, []).append((lat, lng, pop, feat, cc, gid))
            count += 1

    _zh_alias_index = index
    logger.info("zh_alias_index loaded: %d entries, %d unique names", count, len(index))
    return _zh_alias_index


def _resolve_from_zh_alias(
    name: str,
    parent_coord: tuple[float, float] | None = None,
) -> tuple[float, float] | None:
    """Look up a name in the Chinese alternate name index.

    Disambiguation:
      - If parent_coord is provided and multiple entries exist, prefer the one
        closest to the parent (within 1000km).
      - Otherwise, pick the entry with the highest population.
    """
    idx = _load_zh_alias_index()
    entries = idx.get(name)
    if not entries:
        return None

    if len(entries) == 1:
        return (entries[0][0], entries[0][1])

    # Multiple entries: disambiguate
    if parent_coord:
        # Prefer entry closest to parent within 1000km
        closest = None
        closest_dist = float("inf")
        for lat, lng, pop, feat, cc, gid in entries:
            dist = _haversine_km((lat, lng), parent_coord)
            if dist < closest_dist:
                closest_dist = dist
                closest = (lat, lng)
        if closest and closest_dist < 1000:
            return closest

    # Fallback: highest population (entries already sorted by pop desc from build)
    return (entries[0][0], entries[0][1])


