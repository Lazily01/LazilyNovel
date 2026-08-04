"""add summary column to ai_conversations

Revision ID: e1a2b3c4d5e6
Revises: b4d6e8f0a1c2
Create Date: 2026-08-05

对话结论沉淀：ai_conversations.summary 保存对话中敲定的设定/共识，
下次对话注入 prompt，AI 跨轮记得（用户无感）。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1a2b3c4d5e6"
down_revision: str | None = "c5e7f8a9b0d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ai_conversations", sa.Column("summary", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("ai_conversations", "summary")
