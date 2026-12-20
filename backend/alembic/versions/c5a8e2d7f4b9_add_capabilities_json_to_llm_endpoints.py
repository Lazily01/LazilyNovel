"""add capabilities json to llm_endpoints

Revision ID: c5a8e2d7f4b9
Revises: e3f7a9c1b5d2
Create Date: 2026-09-13

新增 capabilities JSON 列：端点探测出的模型能力（如 json_schema_supported /
reranker_supported / disable_thinking）。NULL = 未探测，逻辑回退到按 base_url
猜测（shared/llm/quirks.py）。方向是「模型事实存数据，不写死在 if 分支里」。
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "c5a8e2d7f4b9"
down_revision = "e3f7a9c1b5d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_endpoints", sa.Column("capabilities", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_endpoints", "capabilities")
