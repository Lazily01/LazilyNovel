"""stories.plots: Text(JSON字符串) → JSONB

2026-09 建书统一管线评审 P1：大纲树从 Text 存 JSON 字符串迁移为原生 JSONB（PG），
可建 GIN 索引、可查询，并与分析引擎端 JSONB 约定对齐；SQLite（测试）走 JSON variant
（模型层 with_variant，本迁移仅涉及 PG）。

数据迁移：旧值为 JSON 字符串文本（serialize_outline 的 json.dumps 产物，含空串默认值）。
- 空串 / 非数组对象起始（非法 JSON 高危行）先置 NULL（大纲缺失可重建，不阻塞迁移）
- 其余行 NULLIF + ::jsonb 转换；如仍有非法 JSON，迁移事务整体回滚并显式报错（响亮失败）

Revision ID: a7c1e9f03b2d
Revises: 88423401
Create Date: 2026-09-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7c1e9f03b2d"
down_revision = "88423401"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1) 脏数据防御：空串、或明显不是 JSON（不以 [ 或 { 开头）的行置 NULL
    op.execute(
        "UPDATE stories SET plots = NULL "
        "WHERE plots IS NOT NULL AND btrim(plots) = ''"
    )
    op.execute(
        "UPDATE stories SET plots = NULL "
        "WHERE plots IS NOT NULL AND btrim(plots) NOT LIKE '[%' "
        "AND btrim(plots) NOT LIKE '{%'"
    )
    # 2) 类型迁移：JSON 字符串文本 → JSONB
    op.alter_column(
        "stories",
        "plots",
        existing_type=sa.Text(),
        type_=postgresql.JSONB(),
        nullable=True,
        postgresql_using="NULLIF(btrim(plots), '')::jsonb",
    )
    # 3) 清掉旧的客户端默认 ""（JSONB 列不允许空串默认）
    op.alter_column("stories", "plots", server_default=sa.text("NULL"))


def downgrade() -> None:
    op.alter_column(
        "stories",
        "plots",
        existing_type=postgresql.JSONB(),
        type_=sa.Text(),
        nullable=True,
        postgresql_using="plots::text",
    )
