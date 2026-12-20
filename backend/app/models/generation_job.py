"""生成任务表：长耗时 LLM 生成（全书规划等）的可视化账本。

背景：小说规划走 SSE 挂在弹窗里，用户关掉弹窗后任务在后台续跑，
但界面上没有任何地方能看到它——花真金白银的任务不能失联。
本表由 SSE 路由在生成开始/推进/结束时写入，Feed 轮询渲染。
"""
from __future__ import annotations

import datetime
import enum

from sqlalchemy import Enum, ForeignKey, Index, Integer, String, Text, func
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from shared.database import Base


class GenerationJobStatus(str, enum.Enum):
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


class GenerationJobKind(str, enum.Enum):
    plan_novel = "plan_novel"      # 一句话建书·全书规划
    plan_script = "plan_script"    # 短剧骨架五件套
    materials = "materials"        # 创作材料（DNA/节拍表）


class GenerationJob(Base):
    __tablename__ = "generation_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 不加 index=True：下方复合索引 ix_generation_jobs_user_created
    # (user_id, created_at) 已按最左前缀覆盖所有 user_id 查询，单列索引纯属冗余。
    # 而且迁移里从未创建过它，留着会让 test_alembic_smoke 报「迁移与模型漂移」。
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[GenerationJobKind] = mapped_column(
        Enum(GenerationJobKind, name="generation_job_kind"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    status: Mapped[GenerationJobStatus] = mapped_column(
        Enum(GenerationJobStatus, name="generation_job_status"),
        nullable=False,
        default=GenerationJobStatus.running,
    )
    chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


Index("ix_generation_jobs_user_created", GenerationJob.user_id, GenerationJob.created_at)
