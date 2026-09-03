"""Request/response models for world structure routes."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from pydantic import BaseModel


class OverrideItem(BaseModel):
    override_type: str
    override_key: str
    override_json: dict


class OverridesBatch(BaseModel):
    overrides: list[OverrideItem]


class HierarchyChangeItem(BaseModel):
    location: str
    new_parent: str | None


class HierarchyChangesRequest(BaseModel):
    changes: list[HierarchyChangeItem]
    location_tiers: dict[str, str] | None = None
