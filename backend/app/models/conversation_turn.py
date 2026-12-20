"""Server-owned conversation runs, independent of an SSE subscriber."""
from __future__ import annotations

import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, func, text
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ConversationTurn(Base):
    __tablename__ = "conversation_turns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    endpoint_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    chapter_context: Mapped[str | None] = mapped_column(Text, nullable=True)
    chapter_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    stop_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reply: Mapped[str] = mapped_column(Text, nullable=False, default="")
    chapter_preview: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_events: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    suggest_save: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


Index("uq_conversation_turn_request", ConversationTurn.conversation_id, ConversationTurn.request_id, unique=True)
Index(
    "uq_conversation_turn_active", ConversationTurn.conversation_id, unique=True,
    postgresql_where=text("status IN ('pending', 'running')"),
    sqlite_where=text("status IN ('pending', 'running')"),
)
Index("ix_conversation_turn_user_created", ConversationTurn.user_id, ConversationTurn.created_at)
