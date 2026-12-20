"""历史建书：市场候选/一句话规划的创作快照（多份、可回看、可恢复）。"""
from __future__ import annotations

import datetime

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class StoryDraft(Base):
    """创作快照：每次生成候选/规划保留一份；建书后标记 status+story_id。"""

    __tablename__ = "story_drafts"
    __table_args__ = (
        Index("ix_story_drafts_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # market_candidates / market_dissect / gen_wizard
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)  # JSON 快照(候选/规划全文)
    story_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 已建书
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending/created/discarded

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
