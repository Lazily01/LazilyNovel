"""GeoNames 单条记录模型（自 geo_resolver 拆分）。"""
from __future__ import annotations

from dataclasses import dataclass


# ── Data model ───────────────────────────────────────────


@dataclass(slots=True)
class GeoEntry:
    """A single GeoNames record."""
    lat: float
    lng: float
    feature_code: str
    population: int
    name: str  # primary name for logging


