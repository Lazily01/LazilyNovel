"""add embedding to llm_endpoint_kind enum

Revision ID: e8f6a2b1c9d4
Revises: 57d4074b3533
Create Date: 2026-07-31

代码中 LLMEndpointKind 已包含 embedding，但数据库枚举类型遗漏了此值。
PostgreSQL 枚举只能通过 ALTER TYPE ... ADD VALUE 追加，不能删除/重命名。
"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "e8f6a2b1c9d4"
down_revision = "a7653849f4b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PostgreSQL: 给已有枚举追加新值（IF NOT EXISTS 防止重复执行报错）
    # SQLite: 枚举以 VARCHAR 存储，无 ALTER TYPE，跳过
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TYPE llm_endpoint_kind ADD VALUE IF NOT EXISTS 'embedding'")


def downgrade() -> None:
    # PostgreSQL 不支持从枚举中移除值。
    # 如需回滚，只能重建枚举类型（风险高，此处留空）。
    pass
