"""add prompt_templates table + stories.style_template_id

Revision ID: d7c9e1f2a3b4
Revises: 80e0a389c7e8
Create Date: 2026-08-26

风格层提示词模板：官方预设（kind=official）+ 用户自定义（kind=custom），
增量注入写作引擎；stories 增加 style_template_id 记录作品选择的风格模板。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7c9e1f2a3b4"
down_revision: str | None = "80e0a389c7e8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "prompt_templates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=True, default=""),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("tags", sa.String(200), nullable=True, default=""),
        sa.Column("kind", sa.String(20), nullable=False, default="custom"),
        sa.Column("creator_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("usage_count", sa.Integer(), nullable=False, default=0),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), onupdate=sa.func.now(), nullable=False),
    )
    op.create_index("ix_prompt_templates_creator", "prompt_templates", ["creator_id"])
    op.create_index(
        "ix_prompt_templates_kind_usage",
        "prompt_templates",
        ["kind", sa.text("usage_count DESC")],
    )
    op.add_column(
        "stories",
        sa.Column(
            "style_template_id",
            sa.Integer(),
            sa.ForeignKey("prompt_templates.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_stories_style_template", "stories", ["style_template_id"])


def downgrade() -> None:
    op.drop_index("ix_stories_style_template", table_name="stories")
    op.drop_column("stories", "style_template_id")
    op.drop_index("ix_prompt_templates_kind_usage", table_name="prompt_templates")
    op.drop_index("ix_prompt_templates_creator", table_name="prompt_templates")
    op.drop_table("prompt_templates")
