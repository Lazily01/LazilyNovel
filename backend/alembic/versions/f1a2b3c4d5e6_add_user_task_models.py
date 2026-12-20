"""add user_task_models table

Revision ID: f1a2b3c4d5e6
Revises: e2f3a4b5c6d7
Create Date: 2026-08-26

任务模型路由：用户为每个写作任务（agent/beats/write/revise/check）指定 LLM 端点。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: str | None = "e2f3a4b5c6d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_task_models",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task", sa.String(20), nullable=False),
        sa.Column("endpoint_id", sa.Integer(), sa.ForeignKey("llm_endpoints.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), onupdate=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "task", name="uq_user_task_models_user_task"),
    )
    op.create_index("ix_user_task_models_user", "user_task_models", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_task_models_user", table_name="user_task_models")
    op.drop_table("user_task_models")
