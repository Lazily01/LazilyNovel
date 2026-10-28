"""剧本作品的大纲五件套存储（剧本写作：从零到一）。"""
from __future__ import annotations

import datetime

from sqlalchemy import ForeignKey, Integer, Text, func
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ScriptOutline(Base):
    """剧本大纲（五件套 JSON）：人物表 / 场景表 / 爽点表 / 分集梗概 / 改编说明。

    结构与 shuohao-skills 的 outline.json 兼容（params / adaptation / characters /
    scenes / beats / episodes），未来可直接复用它的 render/validate 报告。
    """

    __tablename__ = "script_outlines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    # 五件套 JSON 字符串（与 story.plots 一致，Text 存 JSON）
    outline: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    # 骨架生成进度 0-100（任务中心反馈用；生成完成=100）
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
