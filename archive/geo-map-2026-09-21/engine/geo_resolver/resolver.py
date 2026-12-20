"""GeoResolver：地名 → 真实经纬度解析（自 geo_resolver 拆分，类保持完整职责）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import io
import logging
import math
import zipfile
from pathlib import Path

import httpx

from src.infra.config import GEONAMES_DIR

from .constants import _GEO_SUFFIXES, _NON_GEO_PATTERNS, _NOTABLE_FEATURE_CODES
from .datasets import DATASET_REGISTRY
from .geo_entry import GeoEntry
from .helpers import _has_cjk, _haversine_km, _pick_best_entry
from .supplements import _SUPPLEMENT_CN, _SUPPLEMENT_GEO
from .zh_alias import _load_zh_alias_index, _resolve_from_zh_alias

logger = logging.getLogger("src.services.geo_resolver")

# ── GeoResolver ──────────────────────────────────────────


class GeoResolver:
    """Resolve place names to real-world coordinates via GeoNames.

    Supports multiple datasets. Index is cached at class level per dataset key
    to avoid redundant parsing across requests.
    """

    # Class-level index caches: {dataset_key: {name: [GeoEntry, ...]}}
    _indexes: dict[str, dict[str, list[GeoEntry]]] = {}

    def __init__(self, dataset_key: str = "cn") -> None:
        if dataset_key not in DATASET_REGISTRY:
            raise ValueError(f"Unknown geo dataset: {dataset_key!r}")
        self.dataset_key = dataset_key
        self.config = DATASET_REGISTRY[dataset_key]

    # ── Data download & loading ──────────────────────────

    def _tsv_path(self) -> Path:
        return GEONAMES_DIR / self.config.zip_member

    async def _ensure_data(self) -> None:
        """Download the dataset zip from GeoNames if the TSV doesn't exist."""
        tsv = self._tsv_path()
        if tsv.exists():
            return
        GEONAMES_DIR.mkdir(parents=True, exist_ok=True)
        logger.info(
            "Downloading GeoNames dataset [%s] from %s ...",
            self.dataset_key, self.config.url,
        )
        async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
            resp = await client.get(self.config.url)
            resp.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            # Extract the specific target file (not readme.txt etc.)
            target = self.config.zip_member
            if target in zf.namelist():
                zf.extract(target, GEONAMES_DIR)
                logger.info("Extracted %s to %s", target, GEONAMES_DIR)
            else:
                # Fallback: extract largest .txt file (likely the data file)
                txt_members = [
                    m for m in zf.namelist()
                    if m.endswith(".txt") and not m.lower().startswith("readme")
                ]
                if txt_members:
                    chosen = max(txt_members, key=lambda m: zf.getinfo(m).file_size)
                    zf.extract(chosen, GEONAMES_DIR)
                    # Rename to expected name if different
                    if chosen != target:
                        (GEONAMES_DIR / chosen).rename(GEONAMES_DIR / target)
                    logger.info("Extracted %s as %s", chosen, target)
        if not tsv.exists():
            raise FileNotFoundError(f"Expected {tsv} after extraction")
        logger.info("GeoNames dataset [%s] ready at %s", self.dataset_key, tsv)

    def _load_index(self) -> dict[str, list[GeoEntry]]:
        """Parse the GeoNames TSV into an in-memory lookup dict.

        Key = place name (primary + Chinese/CJK alternate names).
        Value = list of GeoEntry (multiple entries can share the same name).

        GeoNames TSV columns (tab-separated, 19 fields):
          0:geonameid  1:name  2:asciiname  3:alternatenames
          4:latitude  5:longitude  6:feature_class  7:feature_code
          8:country_code  9:cc2  10:admin1  11:admin2  12:admin3  13:admin4
          14:population  15:elevation  16:dem  17:timezone  18:modification_date
        """
        if self.dataset_key in GeoResolver._indexes:
            return GeoResolver._indexes[self.dataset_key]

        tsv = self._tsv_path()
        logger.info("Loading GeoNames index [%s] from %s ...", self.dataset_key, tsv)
        index: dict[str, list[GeoEntry]] = {}
        count = 0

        with open(tsv, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 15:
                    continue
                try:
                    lat = float(parts[4])
                    lng = float(parts[5])
                    feature_code = parts[7]
                    population = int(parts[14]) if parts[14] else 0
                except (ValueError, IndexError):
                    continue

                primary_name = parts[1].strip()
                entry = GeoEntry(
                    lat=lat, lng=lng,
                    feature_code=feature_code,
                    population=population,
                    name=primary_name,
                )

                # Index by primary name
                if primary_name:
                    index.setdefault(primary_name, []).append(entry)

                # Index by alternate names (focus on CJK names for Chinese lookup)
                alt_names = parts[3] if len(parts) > 3 else ""
                if alt_names:
                    for alt in alt_names.split(","):
                        alt = alt.strip()
                        if not alt or alt == primary_name:
                            continue
                        # For "cn" dataset: only index CJK alternate names
                        # For "world" dataset: index all alternate names
                        #   (catches Chinese translations like 伦敦, 巴黎, etc.)
                        if self.dataset_key == "cn" and not _has_cjk(alt):
                            continue
                        index.setdefault(alt, []).append(entry)
                count += 1

        GeoResolver._indexes[self.dataset_key] = index
        logger.info(
            "GeoNames index [%s] loaded: %d records, %d unique lookup keys",
            self.dataset_key, count, len(index),
        )
        return index

    # ── Name resolution ──────────────────────────────────

    async def ensure_ready(self) -> None:
        """Ensure dataset is downloaded and index is loaded."""
        await self._ensure_data()
        self._load_index()

    def resolve_names(
        self, names: list[str],
        parent_map: dict[str, str | None] | None = None,
    ) -> dict[str, tuple[float, float]]:
        """Resolve a list of place names to (lat, lng) coordinates.

        Resolution order (curated data beats noisy data):
          1. Curated supplement dictionaries (CN then GEO for cn dataset,
             GEO then CN for world dataset)
          2. Chinese alternate name index (zh_geonames.tsv, world dataset only)
          3. Exact match from GeoNames index
          4. Suffix stripping (remove common Chinese geographic suffixes)
          5. Disambiguation: prefer higher admin level, then population

        Two-pass strategy when parent_map is provided:
          - Pass 1: resolve all names (supplement + GeoNames)
          - Pass 2: validate ALL non-supplement GeoNames matches against
            parent coordinates. Threshold is dataset-aware: 1000km for CN
            (tight — catches same-name cities in wrong provinces), 5000km
            for world (loose — novel parent hierarchies are often wrong or
            overly broad, and real locations can be far from country centroids).
            This catches false positives like 桃园→台湾 (should be near
            涿郡 in Hebei) and 巴西→Brazil (should be in Sichuan).

        Returns dict of {name: (lat, lng)} for successfully resolved names.
        """
        index = self._load_index()
        use_zh_alias = self.dataset_key == "world"
        result: dict[str, tuple[float, float]] = {}
        supplement_names: set[str] = set()  # supplement matches (trusted, skip validation)
        geonames_matches: set[str] = set()  # GeoNames matches (need parent validation)

        # Dataset-aware supplement priority: CN dataset checks CN first,
        # world dataset checks GEO first. This handles ambiguous names like
        # 巴西 (Sichuan commandery vs Brazil country).
        if self.dataset_key == "cn":
            sup_order = (_SUPPLEMENT_CN, _SUPPLEMENT_GEO)
        else:
            sup_order = (_SUPPLEMENT_GEO, _SUPPLEMENT_CN)

        for name in names:
            if not name or len(name) < 2:
                continue

            # Level 1: curated supplement (highest priority — prevents mismatches
            # like 西域→浙江西域村, 长安→石家庄长安区, 天山→内蒙古天山镇)
            sup = sup_order[0].get(name) or sup_order[1].get(name)
            if sup:
                result[name] = sup
                supplement_names.add(name)
                continue

            # Skip obviously non-geographic names before GeoNames lookup.
            # Generic Chinese words like 丛林(jungle), 花园(garden), 河边(riverside)
            # can match real Chinese place names in GeoNames, causing wrong coordinates.
            if _NON_GEO_PATTERNS.search(name):
                continue

            # Level 2: Chinese alternate name index (world dataset only)
            if use_zh_alias:
                parent_coord = None
                if parent_map:
                    p = parent_map.get(name)
                    if p and p in result:
                        parent_coord = result[p]
                zh_coord = _resolve_from_zh_alias(name, parent_coord)
                if zh_coord:
                    result[name] = zh_coord
                    geonames_matches.add(name)
                    continue

            # Level 3: exact match from GeoNames
            entries = index.get(name)

            # Level 4: suffix stripping
            if not entries:
                stripped = _GEO_SUFFIXES.sub("", name)
                if stripped and stripped != name and len(stripped) >= 2:
                    entries = index.get(stripped)

            if entries:
                # Disambiguation: pick best entry
                best = _pick_best_entry(entries)
                result[name] = (best.lat, best.lng)
                geonames_matches.add(name)

        # Pass 2: validate ALL non-supplement matches against parent proximity.
        # GeoNames is noisy — common Chinese words match real places in wrong
        # provinces (桃园→台湾, 平原→云南, 海滨→加州). Parent proximity catches these.
        # Threshold is dataset-aware: CN=1000km (tight), world=5000km (loose).
        # World dataset needs larger radius because:
        #   1. Novel parent hierarchies are unreliable (旧金山→内布拉斯加州)
        #   2. Country centroids can be far from coastal cities (上海→中国=1800km)
        #   3. zh_geonames.tsv already disambiguates by population, reducing false positives
        max_dist_km = 1000 if self.dataset_key == "cn" else 5000
        if parent_map and geonames_matches:
            to_remove: list[str] = []
            for name in geonames_matches:
                if name not in result:
                    continue
                parent = parent_map.get(name)
                if not parent:
                    continue
                parent_coord = result.get(parent)
                if not parent_coord:
                    continue
                child_coord = result[name]
                dist = _haversine_km(child_coord, parent_coord)
                if dist > max_dist_km:
                    logger.info(
                        "Discarding GeoNames match %s→(%.1f,%.1f): "
                        "%.0fkm from parent %s→(%.1f,%.1f)",
                        name, child_coord[0], child_coord[1],
                        dist, parent, parent_coord[0], parent_coord[1],
                    )
                    to_remove.append(name)
            for name in to_remove:
                del result[name]

        logger.info(
            "GeoResolver[%s]: resolved %d / %d names (%.0f%%, %d supplement + %d GeoNames)",
            self.dataset_key, len(result), len(names),
            100 * len(result) / max(len(names), 1),
            len(supplement_names), len(result) - len(supplement_names),
        )
        return result

    def detect_geo_type(self, names: list[str]) -> str:
        """Detect whether the novel's locations are realistic, mixed, or fantasy.

        Two-stage filtering:
          1. Exclude obviously non-geographic names (rooms, positional words, etc.)
          2. Only count "notable" matches — places with population >= 5000 or
             county-level+ administrative feature codes. This prevents the massive
             false-positive rate caused by tiny villages (pop=0) in GeoNames CN
             that share names with common Chinese words (上房, 后门, 角门, 稻香村).

        Thresholds are lower than naive matching because the notable filter
        dramatically reduces false positives (e.g., 红楼梦 drops from 21.7%
        raw match to 3.5% notable match).

        Returns:
          - "realistic": >= 20% notable matches (travel/adventure novels)
          - "mixed": >= 15% notable matches (historical/wuxia with real geography)
          - "fantasy": < 15% notable matches (mansion/xianxia/pure fiction)
        """
        if not names:
            return "fantasy"

        # Filter to plausible geographic names only
        geo_names = [n for n in names if not _NON_GEO_PATTERNS.search(n)]
        if not geo_names:
            return "fantasy"

        # Count only notable matches (pop >= 5000 or admin-level)
        notable_count = self._count_notable_matches(geo_names)
        ratio = notable_count / len(geo_names)

        if ratio >= 0.20:
            geo_type = "realistic"
        elif ratio >= 0.15:
            geo_type = "mixed"
        else:
            geo_type = "fantasy"

        logger.info(
            "GeoResolver[%s]: geo_type=%s (notable %d/%d geo-plausible = %.0f%%, "
            "filtered %d non-geo from %d total)",
            self.dataset_key, geo_type, notable_count, len(geo_names),
            ratio * 100, len(names) - len(geo_names), len(names),
        )
        return geo_type

    def _count_notable_matches(self, names: list[str]) -> int:
        """Count names that match notable geographic entries for detection.

        Stricter than resolve_names():
          - Exact match only (no suffix stripping — "宁国府"→"宁国" creates
            false positives for mansion novels like 红楼梦)
          - Only county-level+ admin divisions (ADM1-3, PPLA-PPLA3, PPLC)
            or places with population >= 5000 count as notable
          - Excludes PPL (generic populated place, pop=0) and ADM4 (sub-district)
            which match common Chinese words like 后门, 角门, 大观园, 玉皇庙
        """
        index = self._load_index()
        use_zh_alias = self.dataset_key == "world"
        zh_idx = _load_zh_alias_index() if use_zh_alias else {}
        count = 0
        for name in names:
            if not name or len(name) < 2:
                continue
            # Curated supplement entries are always notable
            if name in _SUPPLEMENT_CN or name in _SUPPLEMENT_GEO:
                count += 1
                continue
            # Chinese alternate name index: entries with pop >= 5000 or notable feature
            if use_zh_alias and name in zh_idx:
                entries = zh_idx[name]
                # Best entry = first (sorted by pop desc at build time)
                best = entries[0]
                best_pop, best_feat = best[2], best[3]
                if best_feat in _NOTABLE_FEATURE_CODES or best_pop >= 5000:
                    count += 1
                    continue
            # Exact match only — no suffix stripping for detection
            entries = index.get(name)
            if entries:
                best = _pick_best_entry(entries)
                if best.feature_code in _NOTABLE_FEATURE_CODES or best.population >= 5000:
                    count += 1
        return count

    # ── Mercator projection ──────────────────────────────

    def project_to_canvas(
        self,
        resolved: dict[str, tuple[float, float]],
        locations: list[dict],
        canvas_w: int,
        canvas_h: int,
        *,
        padding: float = 0.08,
    ) -> list[dict]:
        """Project resolved lat/lng to canvas coordinates using Mercator projection.

        Returns a layout list compatible with layout_to_list() output format:
          [{"name": str, "x": float, "y": float, "radius": int}, ...]

        Only includes resolved locations. Unresolved locations are handled
        separately by place_unresolved_near_neighbors().
        """
        if not resolved:
            return []

        # Mercator projection: lng → x, lat → y via log(tan)
        projected: dict[str, tuple[float, float]] = {}
        for name, (lat, lng) in resolved.items():
            mx = lng  # longitude maps linearly to x
            my = math.degrees(
                math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
            )
            projected[name] = (mx, my)

        # Compute bounding box of projected points
        xs = [p[0] for p in projected.values()]
        ys = [p[1] for p in projected.values()]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)

        # Avoid division by zero if all points are at the same location
        span_x = max_x - min_x or 1.0
        span_y = max_y - min_y or 1.0

        # Fit to canvas with padding, preserving aspect ratio
        pad_x = canvas_w * padding
        pad_y = canvas_h * padding
        usable_w = canvas_w - 2 * pad_x
        usable_h = canvas_h - 2 * pad_y

        scale = min(usable_w / span_x, usable_h / span_y)
        # Center the map
        offset_x = pad_x + (usable_w - span_x * scale) / 2
        offset_y = pad_y + (usable_h - span_y * scale) / 2

        # Build location lookup for radius calculation
        loc_by_name = {loc["name"]: loc for loc in locations}

        result: list[dict] = []
        for name, (mx, my) in projected.items():
            cx = offset_x + (mx - min_x) * scale
            # Invert Y axis (canvas Y increases downward, latitude increases upward)
            cy = offset_y + (max_y - my) * scale

            loc = loc_by_name.get(name, {})
            mention = loc.get("mention_count", 1)
            level = loc.get("level", 0)
            radius = max(15, min(60, 10 + mention * 2 + (3 - level) * 5))

            result.append({
                "name": name,
                "x": round(cx, 1),
                "y": round(cy, 1),
                "radius": radius,
            })

        return result


