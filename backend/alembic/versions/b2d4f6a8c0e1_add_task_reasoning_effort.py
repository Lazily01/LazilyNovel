"""add nullable reasoning_effort column to user_task_models

Revision ID: b2d4f6a8c0e1
Revises: a1c3e5f7b9d2
Create Date: 2026-12-24

允许用户为每个写作任务槽位单独设置思考强度（off / low / medium / high，NULL=自动）。
"""
import sqlalchemy as sa
from alembic import op

revision = "b2d4f6a8c0e1"
down_revision = "a1c3e5f7b9d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_task_models",
        sa.Column("reasoning_effort", sa.String(16), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_task_models", "reasoning_effort")
