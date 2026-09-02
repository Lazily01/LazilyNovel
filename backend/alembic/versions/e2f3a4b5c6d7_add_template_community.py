"""add template community: is_public column + favorites table

Revision ID: e2f3a4b5c6d7
Revises: d7c9e1f2a3b4
Create Date: 2026-08-26

模板社区三栏目（公开/收藏/自定义）：
- prompt_templates 增加 is_public（自定义模板可公开分享）；
- 新增 prompt_template_favorites（用户收藏）。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2f3a4b5c6d7"
down_revision: str | None = "d7c9e1f2a3b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "prompt_templates",
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index(
        "ix_prompt_templates_public_usage",
        "prompt_templates",
        ["is_public", sa.text("usage_count DESC")],
    )
    op.create_table(
        "prompt_template_favorites",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("template_id", sa.Integer(), sa.ForeignKey("prompt_templates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "template_id", name="uq_template_fav_user_tpl"),
    )
    op.create_index("ix_prompt_template_favorites_user", "prompt_template_favorites", ["user_id"])
    op.create_index("ix_prompt_template_favorites_template", "prompt_template_favorites", ["template_id"])


def downgrade() -> None:
    op.drop_index("ix_prompt_template_favorites_template", table_name="prompt_template_favorites")
    op.drop_index("ix_prompt_template_favorites_user", table_name="prompt_template_favorites")
    op.drop_table("prompt_template_favorites")
    op.drop_index("ix_prompt_templates_public_usage", table_name="prompt_templates")
    op.drop_column("prompt_templates", "is_public")
