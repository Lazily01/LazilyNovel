"""每日写作量日志。"""
from __future__ import annotations

import datetime

from sqlalchemy import (
    Date,
    ForeignKey,
    Integer,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class WritingLog(Base):
    """记录每个用户每天的新增字符数，用于首页统计看板。"""

    __tablename__ = "writing_logs"
    __table_args__ = (
        UniqueConstraint("user_id", "date", name="uq_writing_logs_user_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    date: Mapped[datetime.date] = mapped_column(Date, nullable=False, index=True)
    chars_written: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
