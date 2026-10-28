"""
用量记录 + 审计日志。
"""
from __future__ import annotations

import datetime
import enum

from sqlalchemy import ForeignKey, Index, Integer, String, func
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class UsageKind(str, enum.Enum):
    text = "text"
    image = "image"


class UsageLog(Base):
    """每次调用 LLM/图像 API 后落一条，用于配额统计 + 审计。"""

    __tablename__ = "usage_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )

    kind: Mapped[UsageKind] = mapped_column(String(10), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)

    tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    images: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    chapter_id: Mapped[int | None] = mapped_column(
        ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    story_id: Mapped[int | None] = mapped_column(
        ForeignKey("stories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # 章节尚未创建时暂存章号；正文落库时原子回填 chapter_id 并清空本列。
    pending_chapter_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_estimate_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 「这次调用在干什么」：draft / revise / check / assist / chat（见 usage_tracker.usage_purpose）。
    # 章节级归属只能回答「这章花了多少」，分不出钱和时间花在写、改、还是查上。
    purpose: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    # 一次调用的墙钟耗时（含内部重试与退避）。空值 = 迁移前的历史行。
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    success: Mapped[bool] = mapped_column(default=True, nullable=False)
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False, index=True
    )


# 高频查询：当日某用户的用量
Index("ix_usage_logs_user_kind_created", UsageLog.user_id, UsageLog.kind, UsageLog.created_at)
Index("ix_usage_logs_story_pending_chapter", UsageLog.story_id, UsageLog.pending_chapter_number)
