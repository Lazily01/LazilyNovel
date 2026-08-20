from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from pathlib import Path

import numpy as np
from scipy.optimize import differential_evolution
from scipy.spatial import Delaunay, Voronoi

from src.infra.config import DATA_DIR

logger = logging.getLogger(__name__)

from src.infra.config import DATA_DIR

logger = logging.getLogger(__name__)

# Canvas coordinate range (16:9 aspect ratio)
CANVAS_WIDTH = 1600
CANVAS_HEIGHT = 900
CANVAS_MIN_X = 100
CANVAS_MAX_X = CANVAS_WIDTH - 100
CANVAS_MIN_Y = 60
CANVAS_MAX_Y = CANVAS_HEIGHT - 60

# Spatial scale → canvas size mapping (width, height) — 16:9 ratio
SPATIAL_SCALE_CANVAS: dict[str, tuple[int, int]] = {
    "interstellar": (12000, 6750),
    "cosmic": (8000, 4500),
    "planetary": (6400, 3600),
    "continental": (4800, 2700),
    "national": (3200, 1800),
    "city": (2400, 1350),
    "district": (1600, 900),
    "building": (1200, 675),
    "room": (800, 450),
    # Legacy aliases (backward compat)
    "urban": (1600, 900),
    "local": (800, 450),
}

# Base minimum spacing between any two locations (pixels).
# Dynamically adjusted in ConstraintSolver.__init__ via canvas_w * 0.015.
MIN_SPACING = 30

# Direction margin — how far A must exceed B in the expected axis
DIRECTION_MARGIN = 50

# Containment radius for parent locations
PARENT_RADIUS = 120
PARENT_RADIUS_BY_TIER: dict[str, float] = {
    "continent": 300,
    "kingdom": 200,
    "region": 150,
    "city": 100,
    "site": 60,
    "building": 40,
}

# Separation minimum distance
SEPARATION_DIST = 150

# Adjacent target distance
ADJACENT_DIST = 80

# Cluster grouping target distance
CLUSTER_DIST = 100

# Default distance for unquantified "near" references
DEFAULT_NEAR_DIST = 60
DEFAULT_FAR_DIST = 300

# Confidence priority for conflict resolution
_CONF_RANK = {"high": 3, "medium": 2, "low": 1}

# ── Non-geographic location detection ──────────────
# Keywords that indicate celestial / underworld / metaphysical locations.
_CELESTIAL_KEYWORDS = ("天宫", "天庭", "天门", "天界", "三十三天", "大罗天",
                       "离恨天", "兜率宫", "凌霄殿", "蟠桃园", "瑶池",
                       "灵霄宝殿", "南天门", "北天门", "东天门", "西天门",
                       "九天应元府")
_UNDERWORLD_KEYWORDS = ("地府", "冥界", "幽冥", "阴司", "阴曹", "黄泉",
                        "奈何桥", "阎罗殿", "森罗殿", "枉死城")

# Celestial locations placed in top zone (small Y in SVG), underworld in bottom
_CELESTIAL_Y_RANGE = (CANVAS_MIN_Y, CANVAS_MIN_Y + 30)
_UNDERWORLD_Y_RANGE = (CANVAS_MAX_Y - 30, CANVAS_MAX_Y)

# ── Direction mapping ───────────────────────────────

_DIRECTION_VECTORS: dict[str, tuple[int, int]] = {
    # (dx_sign, dy_sign): +x = east (right), -y = north (up in SVG)
    "north_of": (0, -1),
    "south_of": (0, 1),
    "east_of": (1, 0),
    "west_of": (-1, 0),
    "northeast_of": (1, -1),
    "northwest_of": (-1, -1),
    "southeast_of": (1, 1),
    "southwest_of": (-1, 1),
}

# ── Region layout ─────────────────────────────────

# Direction → bounding box zone (x1, y1, x2, y2) on 1600×900 canvas.
# SVG convention: +x = east (right), +y = south (down). North = small Y.
DIRECTION_ZONES: dict[str, tuple[float, float, float, float]] = {
    "east":   (960, 180, 1550, 720),
    "west":   (50, 180, 640, 720),
    "north":  (320, 50, 1280, 315),
    "south":  (320, 585, 1280, 850),
    "center": (480, 270, 1120, 630),
}

# Pastel palette for region boundary rendering (direction → RGBA-like hex)
_REGION_COLORS: dict[str, str] = {
    "east":   "#6699CC",  # steel blue
    "west":   "#CC9966",  # warm tan
    "south":  "#CC6666",  # soft red
    "north":  "#66AA99",  # teal
    "center": "#9966AA",  # purple
}
_REGION_COLOR_FALLBACK = "#999999"
