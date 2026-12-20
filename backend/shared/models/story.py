"""
故事 / 卷 / 资产组（设定组）。
"""
from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared.database import Base

if TYPE_CHECKING:
    from shared.models.chapter import Chapter


class Story(Base):
    __tablename__ = "stories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # PR1 nullable，PR2 改 NOT NULL + 数据回填
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )

    title: Mapped[str] = mapped_column(String(255), nullable=False, default="未命名故事")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, default="")
    cover_image: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ref_image: Mapped[str | None] = mapped_column(String(500), nullable=True)
    character_profiles: Mapped[str | None] = mapped_column(Text, nullable=True, default="")

    # 元数据
    length_type: Mapped[str | None] = mapped_column(String(20), nullable=True, default="long")
    perspective: Mapped[str | None] = mapped_column(String(20), nullable=True, default="third")
    audience: Mapped[str | None] = mapped_column(String(20), nullable=True, default="all")
    genre: Mapped[str | None] = mapped_column(String(40), nullable=True, default="")
    # 大纲树（JSON 数组）：PG 用 JSONB（可 GIN 索引/可查询），SQLite 用 JSON（测试环境）。
    # 2026-09 从 Text(JSON字符串) 迁移；读取兼容走 outline_service.parse_outline（str/list 双收）。
    plots: Mapped[list | None] = mapped_column(
        JSONB().with_variant(JSON(), "sqlite"), nullable=True, default=None
    )
    moods: Mapped[str | None] = mapped_column(Text, nullable=True, default="")
    era: Mapped[str | None] = mapped_column(String(40), nullable=True, default="")

    # 建书访谈落下的故事圣经：主角 / 动机 / 核心冲突 / 开场钩子。
    # 访谈聊完就存这里，写手起稿时注入 prompt —— 不存的话访谈成果一出弹窗就没了。
    bible: Mapped[dict | None] = mapped_column(
        JSONB().with_variant(JSON(), "sqlite"), nullable=True, default=None
    )

    # 文风约束（JSON 字符串，拆书提取后存入）
    style_constraint: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 风格层模板（prompt_templates）：写作引擎注入用，可切换
    style_template_id: Mapped[int | None] = mapped_column(
        ForeignKey("prompt_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False, index=True
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
    # 非空 = 在回收站。删除不再直接清库/文件，作者可恢复；永久删除走 purge。
    deleted_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime, nullable=True, index=True
    )

    chapters: Mapped[list["Chapter"]] = relationship(
        "Chapter",
        back_populates="story",
        order_by="Chapter.chapter_number",
        cascade="all, delete-orphan",
    )
    asset_groups: Mapped[list["StoryAssetGroup"]] = relationship(
        "StoryAssetGroup",
        back_populates="story",
        order_by="StoryAssetGroup.id",
        cascade="all, delete-orphan",
    )
    volumes: Mapped[list["Volume"]] = relationship(
        "Volume",
        back_populates="story",
        order_by="Volume.volume_number",
        cascade="all, delete-orphan",
    )

    @property
    def has_character_profiles(self) -> bool:
        return bool((self.character_profiles or "").strip())


class Volume(Base):
    """卷：故事下的章节分组容器。"""

    __tablename__ = "volumes"
    __table_args__ = (
        UniqueConstraint("story_id", "volume_number", name="uq_volumes_story_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False
    )
    volume_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="未命名卷")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    story: Mapped[Story] = relationship("Story", back_populates="volumes")
    chapters: Mapped[list["Chapter"]] = relationship(
        "Chapter",
        back_populates="volume",
        order_by="Chapter.chapter_number",
    )


class StoryAssetGroup(Base):
    __tablename__ = "story_asset_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="设定组")
    character_profiles: Mapped[str | None] = mapped_column(Text, nullable=True, default="")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    story: Mapped[Story] = relationship("Story", back_populates="asset_groups")
    chapters: Mapped[list["Chapter"]] = relationship(
        "Chapter", back_populates="asset_group"
    )

    @property
    def has_character_profiles(self) -> bool:
        return bool((self.character_profiles or "").strip())


# 用户 + 创建时间（首页书架查询）
Index("ix_stories_user_created", Story.user_id, Story.created_at.desc())
