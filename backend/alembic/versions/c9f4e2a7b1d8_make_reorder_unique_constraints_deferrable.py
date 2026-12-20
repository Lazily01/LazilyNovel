"""make reorder unique constraints deferrable (single-transaction reorder)

章节/卷重排单事务化（MUST-2）地基：把
- uq_chapters_story_number (chapters.story_id, chapter_number)
- uq_volumes_story_number (volumes.story_id, volume_number)
改为 DEFERRABLE INITIALLY DEFERRED（仅 PostgreSQL）。

配合 story_service.reorder_chapters / reorder_volumes 的单事务实现：
事务内瞬时重号（如 1↔2 互换）合法，提交时统一校验，一次 commit——
消除旧「两阶段写」两次 commit 之间崩溃留下 100000+ 号段脏数据的窗口。

SQLite 分支跳过：SQLite 的 UNIQUE 约束不支持 DEFERRABLE（DDL 直接语法错），
测试环境用 Base.metadata.create_all 建表（模型层声明保持非 deferrable），
不经过本迁移。

Revision ID: c9f4e2a7b1d8
Revises: e6c1a9d4f2b7
Create Date: 2026-09-02
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "c9f4e2a7b1d8"
down_revision: Union[str, None] = "e6c1a9d4f2b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, constraint, columns)
_CONSTRAINTS = [
    ("chapters", "uq_chapters_story_number", ["story_id", "chapter_number"]),
    ("volumes", "uq_volumes_story_number", ["story_id", "volume_number"]),
]


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        # SQLite 不支持 DEFERRABLE UNIQUE；测试/离线环境走 create_all，跳过
        return
    for table, name, columns in _CONSTRAINTS:
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(
            name, table, columns, deferrable=True, initially="DEFERRED"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    for table, name, columns in _CONSTRAINTS:
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(name, table, columns)
