"""通用写作草稿持久化。"""
from __future__ import annotations

import datetime

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class GeneralDraft(Base):
    """通用写作草稿：每个模板每个用户一份（upsert by template_key）。"""

    __tablename__ = "general_drafts"
    __table_args__ = (
        UniqueConstraint("user_id", "template_key", name="uq_general_drafts_user_template"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    template_key: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="未命名草稿")
    content_html: Mapped[str | None] = mapped_column(Text, nullable=True, default="")
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


# 用户 + 更新时间（列表页按最近编辑排序）
Index("ix_general_drafts_user_updated", GeneralDraft.user_id, GeneralDraft.updated_at.desc())
