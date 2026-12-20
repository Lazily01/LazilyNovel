"""地理范围判定与自动解析入口（自 geo_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from .constants import _FANTASY_GENRES
from .helpers import _is_cjk_only
from .resolver import GeoResolver
from .supplements import _SUPPLEMENT_GEO

logger = logging.getLogger("src.services.geo_resolver")

# ── Geo scope detection ──────────────────────────────────


def detect_geo_scope(
    genre_hint: str | None,
    location_names: list[str],
) -> str:
    """Determine which geo dataset to use for a novel.

    Returns:
      - "cn"    — primarily Chinese locations (historical, wuxia, realistic, urban)
      - "world" — international / global locations (adventure, translated novels)
      - "none"  — fantasy / xianxia (skip geo resolution)

    Detection strategy:
      1. If genre is known fantasy → "none"
      2. Check for world-level signals: if location names match ≥ 3 distinct
         countries/continents/oceans from the supplement → "world" (overrides genre)
      3. If genre is known Chinese type → "cn"
      4. Otherwise, analyze location name characteristics
    """
    genre = (genre_hint or "").lower()

    # Definite fantasy → skip
    if genre in _FANTASY_GENRES:
        return "none"

    # Known Chinese genre → CN dataset (checked BEFORE world-level signals,
    # because historical novels reference Chinese seas 渤海/东海/黄海/南海
    # and places like 巴西 that coincidentally match world-level entries).
    # "realistic" novels (平凡的世界) are set in China with mixed real/fictional names.
    # NOTE: "wuxia" is NOT included — some xianxia novels are misclassified
    # as wuxia; they should go through detect_geo_type() for accurate detection.
    if genre in ("historical", "realistic"):
        return "cn"

    # Check world-level signals for unknown/realistic/adventure genres.
    # If the novel mentions multiple countries/continents/oceans, it's world-scope.
    if location_names:
        world_matches = sum(1 for n in location_names if n in _SUPPLEMENT_GEO)
        if world_matches >= 3:
            logger.info(
                "detect_geo_scope: %d names match supplement → world scope",
                world_matches,
            )
            return "world"

    # For unknown/adventure/realistic/urban/other genres: analyze location names
    if not location_names:
        return "cn"  # default

    cjk_only_count = 0
    for name in location_names:
        if _is_cjk_only(name):
            cjk_only_count += 1

    cjk_ratio = cjk_only_count / len(location_names)

    if cjk_ratio > 0.6:
        return "cn"
    else:
        return "world"


async def auto_resolve(
    genre_hint: str | None,
    location_names: list[str],
    major_names: list[str],
    parent_map: dict[str, str | None] | None = None,
    known_geo_type: str | None = None,
) -> tuple[str, str, GeoResolver | None, dict[str, tuple[float, float]]]:
    """High-level entry point: detect scope, load dataset, resolve names.

    Args:
        genre_hint: WorldStructure.novel_genre_hint
        location_names: all location names for resolution
        major_names: major location names (level <= 3) for geo_type detection
        parent_map: {location_name: parent_name} for proximity validation
        known_geo_type: if provided, skip detection and use this geo_type directly.
            Useful when geo_type is already cached on WorldStructure to avoid
            re-detection oscillation across different chapter ranges.

    Returns:
        (geo_scope, geo_type, resolver_or_none, resolved_coords)
    """
    # ── Fast path: caller already knows the geo_type (cached) ──
    if known_geo_type:
        # Apply genre override even on cached values — historical/realistic novels
        # may have been incorrectly classified as "fantasy" before the supplement
        # was expanded.  Upgrade to "mixed" so coordinate resolution runs.
        # NOTE: "wuxia" excluded — xianxia novels (凡人修仙传) are often
        # misclassified as wuxia, and the override incorrectly forces geographic mode.
        if (
            known_geo_type not in ("realistic", "mixed")
            and genre_hint
            and genre_hint.lower() in ("historical", "realistic")
        ):
            logger.info(
                "GeoResolver: cached geo_type '%s' overridden to 'mixed' "
                "for genre '%s'",
                known_geo_type, genre_hint,
            )
            known_geo_type = "mixed"
        if known_geo_type not in ("realistic", "mixed"):
            return ("", known_geo_type, None, {})
        # Need coordinate resolution — still need a dataset
        geo_scope = detect_geo_scope(genre_hint, location_names)
        if geo_scope == "none":
            return (geo_scope, known_geo_type, None, {})
        resolver = GeoResolver(dataset_key=geo_scope)
        await resolver.ensure_ready()
        resolved = resolver.resolve_names(location_names, parent_map)
        return (geo_scope, known_geo_type, resolver, resolved)

    # ── Normal path: detect geo_type from scratch ──
    geo_scope = detect_geo_scope(genre_hint, location_names)

    if geo_scope == "none":
        return geo_scope, "fantasy", None, {}

    resolver = GeoResolver(dataset_key=geo_scope)
    await resolver.ensure_ready()

    geo_type = resolver.detect_geo_type(major_names)

    # Historical/realistic novels are set in the real world — override fantasy to mixed.
    # Ancient place names (荆州, 冀州, 许都) often fail modern GeoNames matching,
    # causing false "fantasy" classification.  Realistic novels (平凡的世界) mix
    # fictional place names with real geography, also triggering false "fantasy".
    # NOTE: "wuxia" excluded — xianxia novels are often misclassified as wuxia,
    # and real wuxia novels have enough real place names for auto-detection.
    if geo_type == "fantasy" and genre_hint and genre_hint.lower() in ("historical", "realistic"):
        logger.info(
            "GeoResolver: genre '%s' overrides geo_type fantasy → mixed "
            "(historical/wuxia novels use real-world geography)",
            genre_hint,
        )
        geo_type = "mixed"

    # If CN dataset matches poorly, try world dataset as fallback
    if geo_type == "fantasy" and geo_scope == "cn":
        logger.info("CN dataset matched poorly, trying world dataset as fallback")
        resolver_world = GeoResolver(dataset_key="world")
        await resolver_world.ensure_ready()
        geo_type_world = resolver_world.detect_geo_type(major_names)
        if geo_type_world != "fantasy":
            # World dataset matched better — use it
            resolved = resolver_world.resolve_names(location_names, parent_map)
            return "world", geo_type_world, resolver_world, resolved

    if geo_type == "fantasy":
        return geo_scope, "fantasy", None, {}

    resolved = resolver.resolve_names(location_names, parent_map)
    return geo_scope, geo_type, resolver, resolved


