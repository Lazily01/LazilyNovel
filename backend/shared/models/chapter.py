"""
章节 / 聊天消息。
"""
from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared.database import Base

if TYPE_CHECKING:
    from shared.models.story import Story, StoryAssetGroup, Volume
    # MangaImage 在 app 侧：relationship 用注册表字符串解析，运行时无需 import


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (
        UniqueConstraint("story_id", "chapter_number", name="uq_chapters_story_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    volume_id: Mapped[int | None] = mapped_column(
        ForeignKey("volumes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    chapter_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True, default="")

    novel_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    scenes_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 纯文本字数缓存（剥 HTML 后长度，口径见 services.chapter_text.count_content_words）。
    # NULL=尚未回填（读侧回退实时计算）；保存正文时同步写入，书架聚合 SUM 此列，避免拉全文。
    word_count: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)

    # 事实抽取去重账本（2026-09-22）：记录「哪一版正文已经抽过事实」，写完/改完一章
    # 再同步时就不必重花一次 LLM（单章 12~36s、~1.4 万 token）。
    # facts_content_hash = 上一次抽取所依据正文的指纹（见 memory_facts._chapter_facts_hash）
    # facts_task_id      = 覆盖本章的引擎任务 id；靠它懒查询任务结局，任务失败/中断则不认账
    # 两者都为 NULL = 没有任何「已抽过」记录 → 宁可多抽一次，也不敢据旧记录跳过。
    facts_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    facts_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    character_profiles: Mapped[str | None] = mapped_column(Text, nullable=True)
    asset_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("story_asset_groups.id", ondelete="SET NULL"), nullable=True, index=True
    )
    ref_image: Mapped[str | None] = mapped_column(String(500), nullable=True)
    color_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    image_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    story: Mapped["Story"] = relationship("Story", back_populates="chapters")
    volume: Mapped["Volume | None"] = relationship("Volume", back_populates="chapters")
    asset_group: Mapped["StoryAssetGroup | None"] = relationship(
        "StoryAssetGroup", back_populates="chapters"
    )
    messages: Mapped[list["ChatMessage"]] = relationship(
        "ChatMessage",
        back_populates="chapter",
        order_by="ChatMessage.created_at",
        cascade="all, delete-orphan",
    )
    images: Mapped[list["MangaImage"]] = relationship(  # noqa: F821 — SQLAlchemy 字符串 forward reference
        "MangaImage",
        back_populates="chapter",
        order_by="MangaImage.image_number",
        cascade="all, delete-orphan",
    )
    revisions: Mapped[list["ChapterRevision"]] = relationship(  # noqa: F821 — SQLAlchemy 字符串 forward reference
        "ChapterRevision",
        back_populates="chapter",
        order_by="ChapterRevision.created_at.desc()",
        cascade="all, delete-orphan",
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    chapter_id: Mapped[int] = mapped_column(
        ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    chapter: Mapped[Chapter] = relationship("Chapter", back_populates="messages")


# 复合索引：查章节所有消息按时间排序
Index("ix_chat_messages_chapter_created", ChatMessage.chapter_id, ChatMessage.created_at)
# 复合索引：故事下所有章节按号排序（list_chapters）
Index("ix_chapters_story_number", Chapter.story_id, Chapter.chapter_number)
