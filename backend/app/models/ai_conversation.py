"""AI 对话会话：按故事持久化的多轮对话。

产品定位：写作页右侧「AI 对话」的工作记忆——
作者断断续续写作时，对话历史跨天保留，且可以开新话题（新会话）。
"""
from __future__ import annotations

import datetime

from sqlalchemy import ForeignKey, Integer, String, Text, func, Index
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class AiConversation(Base):
    """一个对话会话（属于某个故事）。"""

    __tablename__ = "ai_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(100), nullable=False, default="新对话")
    # 对话结论沉淀：每轮回复后后台把「新确认的设定/共识」追加到这里，
    # 下次对话注入 prompt——AI 记得对话里敲定的东西，无需用户手动记录。
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    messages: Mapped[list["AiMessage"]] = relationship(
        "AiMessage",
        back_populates="conversation",
        order_by="AiMessage.created_at",
        cascade="all, delete-orphan",
    )


class AiMessage(Base):
    """对话中的一条消息。"""

    __tablename__ = "ai_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)  # 引用的正文片段
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    conversation: Mapped["AiConversation"] = relationship(
        "AiConversation", back_populates="messages"
    )


Index("ix_ai_messages_conversation_created", AiMessage.conversation_id, AiMessage.created_at)
