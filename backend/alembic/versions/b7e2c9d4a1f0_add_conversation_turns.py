"""Persist conversation turns independently of SSE connections.

Revision ID: b7e2c9d4a1f0
Revises: a4d8f2b6c9e1
"""

import sqlalchemy as sa
from alembic import op

revision = "b7e2c9d4a1f0"
down_revision = "a4d8f2b6c9e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversation_turns",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("chapter_context", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("stop_requested", sa.Boolean(), nullable=False),
        sa.Column("reply", sa.Text(), nullable=False),
        sa.Column("chapter_preview", sa.Text(), nullable=False),
        sa.Column("tool_events", sa.Text(), nullable=False),
        sa.Column("suggest_save", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("uq_conversation_turn_request", "conversation_turns", ["conversation_id", "request_id"], unique=True)
    op.create_index(
        "uq_conversation_turn_active", "conversation_turns", ["conversation_id"], unique=True,
        postgresql_where=sa.text("status IN ('pending', 'running')"),
        sqlite_where=sa.text("status IN ('pending', 'running')"),
    )
    op.create_index("ix_conversation_turn_user_created", "conversation_turns", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_conversation_turn_user_created", table_name="conversation_turns")
    op.drop_index("uq_conversation_turn_active", table_name="conversation_turns")
    op.drop_index("uq_conversation_turn_request", table_name="conversation_turns")
    op.drop_table("conversation_turns")
