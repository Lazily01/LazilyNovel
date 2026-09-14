"""add max_output_tokens to llm_endpoints

Revision ID: e3f7a9c1b5d2
Revises: a7c1e9f03b2d
Create Date: 2026-09-13

新增 max_output_tokens 列：该端点模型单次请求允许的最大输出 tokens。
已有行全部为 NULL（未配置，走代码里的全局兜底上限），向后兼容。
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "e3f7a9c1b5d2"
down_revision = "a7c1e9f03b2d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_endpoints", sa.Column("max_output_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_endpoints", "max_output_tokens")
