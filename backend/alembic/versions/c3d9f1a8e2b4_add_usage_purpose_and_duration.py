"""add usage_logs.purpose / duration_ms

Revision ID: c3d9f1a8e2b4
Revises: f1a4c8e2b7d3
Create Date: 2026-09-22

usage_logs 此前只记「谁花了多少 token」，两件查不到的事：

1. **钱和时间花在干什么上**。章节级归属已经能回答「这一章花了多少」，但分不出
   其中多少是写（draft）、多少是自动修（revise）、多少是一致性检查（check）——
   而「自动修会不会太久」问的正是这个分布。加 purpose 一列。
2. **失败不记账**。用量只在调用成功、且响应里带回 usage 时才落库；上游 429/5xx、
   超时、空正文这些路径只写日志，库里一行都没有。于是一章生成失败三次再成功，
   账面上是「一次调用、十几秒」，与实际的「三次等待、失败两次」完全不符。本次
   同时把耗时（duration_ms）落到行上，失败也照落一行（success=False + error）。

两列都可空：历史行没有这两项数据，读到 NULL 时按「未知」处理（不参与耗时合计、
不计入失败率），不猜、不回填。
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "c3d9f1a8e2b4"
down_revision = "f1a4c8e2b7d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("usage_logs", sa.Column("purpose", sa.String(24), nullable=True))
    op.add_column("usage_logs", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.create_index("ix_usage_logs_purpose", "usage_logs", ["purpose"])


def downgrade() -> None:
    op.drop_index("ix_usage_logs_purpose", table_name="usage_logs")
    op.drop_column("usage_logs", "duration_ms")
    op.drop_column("usage_logs", "purpose")
