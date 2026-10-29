"""每章一次写作运行的账本：阶段、预算、结果（可审计、可恢复）。"""
from __future__ import annotations

import datetime
import uuid

from sqlalchemy import ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import JSON
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ChapterRun(Base):
    """一次正文生成/落库的完整运行记录。

    budget 是**每章**的持久预算（检查/修订/重写/LLM 调用），不是每轮 prompt 的
    临时计数；进程重启后仍能阻止同一章继续超预算。stages 记录
    canon/draft/deterministic/semantic/commit 的真实结果，供 UI 和事后审计。
    """

    __tablename__ = "chapter_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(36), nullable=False, unique=True, index=True,
        default=lambda: uuid.uuid4().hex,
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chapter_number: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    intent: Mapped[str] = mapped_column(String(32), nullable=False, default="write")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running", index=True)
    stages: Mapped[dict] = mapped_column(JSONB().with_variant(JSON(), "sqlite"), nullable=False, default=dict)
    budget: Mapped[dict] = mapped_column(JSONB().with_variant(JSON(), "sqlite"), nullable=False, default=dict)
    canon_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
