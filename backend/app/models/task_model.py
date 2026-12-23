"""任务模型路由：用户可为每个写作任务指定使用的 LLM 端点。

产品定位（对齐 AI_NovelGenerator 的 choose_configs）：
- 每个任务槽位可指定一个文本端点；未指定 = 跟随激活端点（默认行为）；
- 便宜模型做规划/检测，强模型写正文，按需自由组合。
"""
from __future__ import annotations

import datetime

from sqlalchemy import ForeignKey, Index, Integer, String, UniqueConstraint, func
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

# 任务槽位
TASK_AGENT = "agent"      # AI 对话编排（对话 Agent）
TASK_BEATS = "beats"      # 节拍卡规划（plan_chapter）
TASK_WRITE = "write"      # 正文写作（write_chapter）
TASK_REVISE = "revise"    # 修订打磨（revise_chapter / 机械修订）
TASK_ANALYSIS = "analysis"
TASK_CHECK = "check"      # 检测验收（check_chapter / check_appeal）

WRITING_TASKS: tuple[str, ...] = (TASK_AGENT, TASK_BEATS, TASK_WRITE, TASK_REVISE, TASK_CHECK, TASK_ANALYSIS)

TASK_LABELS: dict[str, str] = {
    TASK_AGENT: "AI 对话",
    TASK_ANALYSIS: "图书分析 / 记忆提取",
    TASK_BEATS: "节拍规划",
    TASK_WRITE: "正文写作",
    TASK_REVISE: "修订打磨",
    TASK_CHECK: "检测验收",
}


class UserTaskModel(Base):
    """用户的任务 → 端点 路由。"""

    __tablename__ = "user_task_models"
    __table_args__ = (
        UniqueConstraint("user_id", "task", name="uq_user_task_models_user_task"),
        # 索引名与迁移 f1a2b3c4d5e6 保持一致（不走 ix_<table>_<col> 自动命名）
        Index("ix_user_task_models_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task: Mapped[str] = mapped_column(String(20), nullable=False)
    endpoint_id: Mapped[int] = mapped_column(
        ForeignKey("llm_endpoints.id", ondelete="CASCADE"), nullable=False
    )
    reasoning_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
