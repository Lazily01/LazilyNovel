"""add protocol column to llm_endpoints

Revision ID: f9a7b3c2d1e5
Revises: e8f6a2b1c9d4
Create Date: 2026-07-31

新增 protocol 列，区分 openai 兼容协议与 anthropic 原生协议。
已有行全部默认 'openai'（向后兼容）。
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "f9a7b3c2d1e5"
down_revision = "e8f6a2b1c9d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_endpoints",
        sa.Column("protocol", sa.String(20), nullable=False, server_default="'openai'"),
    )


def downgrade() -> None:
    op.drop_column("llm_endpoints", "protocol")
