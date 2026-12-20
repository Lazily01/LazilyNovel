"""add chapters.content_version (正文乐观锁)

Revision ID: b8f3d1a6c2e9
Revises: d7b2e5f8c1a3
Create Date: 2026-09-23

给 chapters 加正文版本号，供保存接口做乐观锁：PUT /api/chapters/{id}/content
带 base_version，与当前值不一致就回 409，一个字都不写。

背景：自动保存 + 多个标签页/多个编辑器实例在同一个 story 上时，谁最后发请求谁赢，
"手里那版正文是旧的"这一方会无声顶掉新的那版（草稿兜底只保住本机那一份，服务端
新内容照样丢）。加了版本号之后，过期的一方拿到 409，本地草稿保留，由作者决定
是覆盖还是放弃。

- 列 NOT NULL DEFAULT 1，存量行全部落在 1；乐观锁只要求「正文变化时版本变化」，
  起点一致不影响语义，所以不需要回填，也没有回填成本。
- 版本号不是业务代码手工维护的，而是 ORM 事件（shared/models/chapter.py 的
  before_update 钩子）在正文真的变化时 +1 —— 正文写入口有 12 处，逐处记得 +1 是
  不可能的（word_count 曾经就漏了 7 处）。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8f3d1a6c2e9"
down_revision: Union[str, None] = "d7b2e5f8c1a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chapters",
        sa.Column("content_version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_column("chapters", "content_version")
