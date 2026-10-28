"""
漫画图片 + 漫画生成任务（持久化版）。
- MangaJob 替代 main.py 的 MANGA_GENERATION_JOBS 内存 dict
- 重启可恢复 / 多 worker 共享 / SSE 重连可拉历史
"""
from __future__ import annotations

import datetime
import enum
from typing import TYPE_CHECKING

from sqlalchemy import (
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from shared.models.chapter import Chapter


class MangaJobStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


class MangaImage(Base):
    __tablename__ = "manga_images"
    __table_args__ = (
        UniqueConstraint("chapter_id", "image_number", name="uq_manga_images_chapter_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    chapter_id: Mapped[int] = mapped_column(
        ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    image_number: Mapped[int] = mapped_column(Integer, nullable=False)
    image_path: Mapped[str] = mapped_column(String(500), nullable=False)
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    chapter: Mapped["Chapter"] = relationship("Chapter", back_populates="images")


class MangaJob(Base):
    """
    漫画生成长任务。

    - 一个章节同时只能有一个 active job（status in pending/running）
    - 每完成一格 update progress + last_event_at（前端 SSE 拉增量）
    - 失败/取消 → status=failed/cancelled，error 写错误信息
    - 进程重启后，pending/running 状态的 job 应被标记为 failed
      （由 worker 启动时统一回收）
    """

    __tablename__ = "manga_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    chapter_id: Mapped[int] = mapped_column(
        ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True
    )

    status: Mapped[MangaJobStatus] = mapped_column(
        String(20), nullable=False, default=MangaJobStatus.pending, index=True
    )
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_image_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # 配置快照（任务开始时定格，避免中途章节配置改了导致风格漂移）
    color_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="bw")
    quality: Mapped[str | None] = mapped_column(String(20), nullable=True)
    scenes_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 事件 ID（worker 写入，SSE 拉到这个值之后的事件）
    last_event_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_event_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def is_active(self) -> bool:
        return self.status in (MangaJobStatus.pending, MangaJobStatus.running)
