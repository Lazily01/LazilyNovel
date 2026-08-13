"""图谱 / 检索相关端点 schema。

graph.py + prediction.py + character.py 共用的输入。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GraphSearchIn(BaseModel):
    """POST /api/stories/{id}/graph-search、panorama-search 共用。"""

    query: str = Field(..., min_length=1, max_length=2000)


class InsightForgeIn(BaseModel):
    """POST /api/stories/{id}/insight-forge：query + 可选 context。"""

    query: str = Field(..., min_length=1, max_length=2000)
    context: str = Field("", max_length=10_000)


class ForeshadowingStatusIn(BaseModel):
    """POST /api/stories/{id}/foreshadowing/{uuid}/status：作者手动判定。

    后端目前只做空校验，不限定枚举（不同图谱实现可能用不同的 status 字符串）。
    """

    status: str = Field(..., min_length=1, max_length=64)


class EntityUpdateIn(BaseModel):
    """PATCH /api/stories/{id}/entity/{name}：作者修正实体名称/摘要。"""

    name: str | None = Field(None, min_length=1, max_length=200)
    summary: str | None = Field(None, max_length=2000)


class SimulationIn(BaseModel):
    """POST /api/stories/{id}/simulate-characters：角色推演情境。"""

    scenario: str = Field(..., min_length=1, max_length=4000)


class InterviewIn(BaseModel):
    """POST /api/stories/{id}/interview-character：角色访谈。"""

    character_name: str = Field(..., min_length=1, max_length=120)
    question: str = Field(..., min_length=1, max_length=2000)


class ReactChatIn(BaseModel):
    """POST /api/stories/{id}/react-chat：与 ReACT Agent 对话。

    chat_history 留 list[dict] 而非 list[ChatTurn]：
    Agent 的历史结构是后端内部约定，外部 schema 严格化反而增加耦合。
    """

    message: str = Field(..., min_length=1, max_length=4000)
    chat_history: list[dict[str, Any]] = Field(default_factory=list, max_length=200)


class CharacterEnrichIn(BaseModel):
    """POST /api/stories/{id}/character/enrich：单个角色档案丰富化。"""

    character_name: str = Field(..., min_length=1, max_length=120)
    role_type: str = Field("", max_length=32)


class CharacterBatchEnrichIn(BaseModel):
    """POST /api/stories/{id}/character/batch-enrich：批量并行（最多 5 个）。"""

    characters: list[dict[str, Any]] = Field(..., min_length=1, max_length=10)
