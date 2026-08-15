"""add craft_docs table

Revision ID: c8a1b2c3d4e5
Revises: a9e8f7c6b5d4
Create Date: 2026-08-15

六阶段创作工作流的创作材料：故事级文档（确认表/角色DNA/情绪节拍表/进度汇总），
kind 枚举 + upsert（每个故事每种材料一份），正文为 Markdown。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8a1b2c3d4e5"
down_revision: str | None = "a9e8f7c6b5d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "craft_docs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("story_id", sa.Integer(), sa.ForeignKey("stories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(255), nullable=False, default="创作材料"),
        sa.Column("content", sa.Text(), nullable=True, default=""),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), onupdate=sa.func.now(), nullable=False),
        sa.UniqueConstraint("story_id", "kind", name="uq_craft_docs_story_kind"),
    )
    op.create_index("ix_craft_docs_story", "craft_docs", ["story_id"])
    op.create_index("ix_craft_docs_user_story_updated", "craft_docs", ["user_id", "story_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_craft_docs_user_story_updated", table_name="craft_docs")
    op.drop_index("ix_craft_docs_story", table_name="craft_docs")
    op.drop_table("craft_docs")
