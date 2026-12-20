"""章节版本历史。每次保存前自动创建一条快照，支持回退。"""
from __future__ import annotations

import datetime

from sqlalchemy import ForeignKey, Integer, Text, func
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ChapterRevision(Base):
    """每次保存章节正文时自动创建一条历史记录。"""

    __tablename__ = "chapter_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chapter_id: Mapped[int] = mapped_column(
        ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    novel_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    chapter: Mapped["Chapter"] = relationship("Chapter", back_populates="revisions")  # noqa: F821 — SQLAlchemy 字符串 forward reference