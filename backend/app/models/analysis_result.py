"""章节分析结果持久化：让「AI 分析结果会保存在这里」不再是一句空话。

每次分析（一致性检查 / 伏笔追踪 / 时间线 / 脑图等）落一条记录，
前端右侧栏「最近分析结果」区展示，跨会话可回溯。
"""
from __future__ import annotations

import datetime

from sqlalchemy import ForeignKey, Integer, String, Text, func
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AnalysisResult(Base):
    """一次分析任务的产出快照。"""

    __tablename__ = "analysis_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chapter_id: Mapped[int | None] = mapped_column(
        ForeignKey("chapters.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # consistency | foreshadowing | outline | timeline | mindmap | graph
    analysis_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    # 一句话摘要（列表展示用）
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 完整结果 JSON（结构化展示用）
    payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 发现的条目数（冲突数 / 伏笔数 / 事件数…），列表排序和徽标用
    findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False, index=True
    )
