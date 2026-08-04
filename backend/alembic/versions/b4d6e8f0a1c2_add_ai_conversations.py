"""add ai_conversations and ai_messages

Revision ID: b4d6e8f0a1c2
Revises: 0c7d9e4a2b61
Create Date: 2026-08-04

AI 对话持久化：写作页右侧「AI 对话」按故事保存会话与消息，
支持新对话（新会话）与历史回看。
"""
from __future__ import annotations

import datetime
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4d6e8f0a1c2"
down_revision: str | None = "0c7d9e4a2b61"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now_default() -> sa.ColumnDefault:
    """跨数据库时间默认值：PG 用 now()，SQLite 用 CURRENT_TIMESTAMP。"""
    return sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "ai_conversations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("story_id", sa.Integer(), sa.ForeignKey("stories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False, server_default="新对话"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_now_default()),
    )
    op.create_index("ix_ai_conversations_story_id", "ai_conversations", ["story_id"])
    op.create_index("ix_ai_conversations_user_id", "ai_conversations", ["user_id"])

    op.create_table(
        "ai_messages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_now_default()),
    )
    op.create_index("ix_ai_messages_conversation_id", "ai_messages", ["conversation_id"])
    op.create_index("ix_ai_messages_conversation_created", "ai_messages", ["conversation_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_ai_messages_conversation_created", table_name="ai_messages")
    op.drop_index("ix_ai_messages_conversation_id", table_name="ai_messages")
    op.drop_table("ai_messages")
    op.drop_index("ix_ai_conversations_user_id", table_name="ai_conversations")
    op.drop_index("ix_ai_conversations_story_id", table_name="ai_conversations")
    op.drop_table("ai_conversations")
