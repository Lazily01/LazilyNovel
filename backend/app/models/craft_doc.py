"""六阶段创作工作流的创作材料文档（故事级）。"""
from __future__ import annotations

import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CraftDoc(Base):
    """创作材料：每个故事每种材料一份（upsert by story_id + kind）。

    kind: confirmation 确认表 / dna 角色DNA / beats 情绪节拍表 / progress 进度汇总。
    内容为 Markdown 文本，方法论模板由前端按 novel-writer 规范提供。
    """

    __tablename__ = "craft_docs"
    __table_args__ = (
        UniqueConstraint("story_id", "kind", name="uq_craft_docs_story_kind"),
        # 索引名与迁移 c8a1b2c3d4e5 保持一致（不走 ix_<table>_<col> 自动命名）
        Index("ix_craft_docs_story", "story_id"),
        Index("ix_craft_docs_user_story_updated", "user_id", "story_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="创作材料")
    content: Mapped[str | None] = mapped_column(Text, nullable=True, default="")

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
