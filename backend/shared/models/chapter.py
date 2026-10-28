"""
章节 / 聊天消息。
"""
from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    inspect,
)
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared.database import Base
from shared.text_stats import count_content_words

if TYPE_CHECKING:
    from shared.models.story import Story, StoryAssetGroup, Volume
    # MangaImage 在 app 侧：relationship 用注册表字符串解析，运行时无需 import


# 正文已提交、后台事实同步尚未记下任务时的持久标记。首次写章也能在重启时被找回；
# 它不是 SHA-1，sync_chapter_facts 会将其视为待同步并换成真实正文指纹。
FACTS_SYNC_PENDING_HASH = "pending"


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
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False
    )
    volume_id: Mapped[int | None] = mapped_column(
        ForeignKey("volumes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    chapter_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True, default="")

    novel_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    scenes_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 纯文本字数缓存（剥 HTML 后长度，口径见 shared.text_stats.count_content_words）。
    # NULL=尚未回填（读侧回退实时计算）；写入由下方 ORM 钩子自动同步，书架聚合 SUM
    # 此列，避免拉全文。**不要在业务代码里手工赋这个字段** —— 曾经 7 处写正文的
    # 路径忘了同步它，书架与详情同一本书差了 7.9 万字。
    word_count: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)

    # 正文版本号（乐观锁）：正文每次真的变化就 +1，由下方 ORM 钩子维护，与 word_count
    # 同一个收口点。保存接口回传它比对（PUT /api/chapters/{id}/content 的 base_version），
    # 不一致 = 别人（另一个标签页 / 已废弃的编辑器实例 / 服务端就地改写）已经改过正文
    # → 409，让「手里那版是旧的」这一方停手，而不是无声顶掉新的那版。
    # 刻意不用 updated_at 当这个令牌：改标题、改配图、切卷也会动 updated_at，
    # 那会让一次正常的正文保存误报冲突。
    content_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="1", default=1
    )

    # 事实抽取去重账本（2026-09-22）：记录「哪一版正文已经抽过事实」，写完/改完一章
    # 再同步时就不必重花一次 LLM（单章 12~36s、~1.4 万 token）。
    # facts_content_hash = 上一次抽取所依据正文的指纹（见 memory_facts._chapter_facts_hash），
    #                      或首次写入后等待后台同步的 pending 标记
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


# ─── word_count 缓存列的单一收口点 ──────────────────────────
# 挂在 ORM 事件而非各业务写入点：正文的写入口有 12 处（保存/导入/agent 落盘/
# 重写/追加/恢复版本/脚本写集…），逐处记得同步是不可能的，实测就漏了 7 处。
# 挂在这里，任何路径（含将来新增的）都绕不过。
@event.listens_for(Chapter, "before_insert")
def _sync_word_count_on_insert(mapper, connection, target: Chapter) -> None:
    target.word_count = count_content_words(target.novel_content)


@event.listens_for(Chapter, "before_update")
def _sync_word_count_on_update(mapper, connection, target: Chapter) -> None:
    # 只在正文真的变了才重算：改标题等无关更新不该付出 O(正文长度) 的代价。
    if inspect(target).attrs.novel_content.history.has_changes():
        target.word_count = count_content_words(target.novel_content)
        # 版本号同一个判断：只有正文变了才让别人的 base_version 失效。
        target.content_version = (target.content_version or 0) + 1


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    chapter_id: Mapped[int] = mapped_column(
        ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    chapter: Mapped[Chapter] = relationship("Chapter", back_populates="messages")


# 复合索引：查章节所有消息按时间排序
Index("ix_chat_messages_chapter_created", ChatMessage.chapter_id, ChatMessage.created_at)
# chapters 的 (story_id, chapter_number) 不再单独建索引：uq_chapters_story_number
# 唯一约束的索引列清单与它完全相同，重复建只会让章节写入多维护一棵 B 树。
