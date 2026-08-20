"""add script_outlines table

Revision ID: 6f1a2b3c4d5e
Revises: c8a1b2c3d4e5
Create Date: 2026-08-19

剧本写作：每个剧本作品一份大纲五件套（outline.json 兼容结构），
Text 存 JSON 字符串（与 stories.plots 的既有约定一致）。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6f1a2b3c4d5e"
down_revision: str | None = "c8a1b2c3d4e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "script_outlines",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("story_id", sa.Integer(), sa.ForeignKey("stories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("outline", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_script_outlines_user_id", "script_outlines", ["user_id"])
    op.create_index("ix_script_outlines_story_id", "script_outlines", ["story_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_script_outlines_story_id", table_name="script_outlines")
    op.drop_index("ix_script_outlines_user_id", table_name="script_outlines")
    op.drop_table("script_outlines")
