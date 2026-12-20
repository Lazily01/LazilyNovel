"""图谱 / 伏笔相关端点 schema。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ForeshadowingStatusIn(BaseModel):
    """POST /api/stories/{id}/foreshadowing/{uuid}/status：作者手动判定。"""

    status: str = Field(..., min_length=1, max_length=64)
