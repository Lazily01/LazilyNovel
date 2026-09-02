"""drop redundant ix_stories_style_template + add foreshadowing column comments

Revision ID: d5e9f7a2c3b1
Revises: d4a8b6c3e9f1
Create Date: 2026-09-02

1. stories.style_template_id 存在两个同义索引：
   - ix_stories_style_template（d7c9e1f2a3b4 手写）
   - ix_stories_style_template_id（e6c1a9d4f2b7 按 ORM 命名约定补的 FK 索引）
   保留后者（与 ORM 一致），删除前者，消除元数据漂移。
2. foreshadowing_transitions 各列的 comment 此前只在 ORM 模型里声明，
   迁移产物没有，补齐让迁移产物与 Base.metadata 一致。
"""
from __future__ import annotations

from alembic import op

revision = "d5e9f7a2c3b1"
down_revision = "d4a8b6c3e9f1"
branch_labels = None
depends_on = None

_FORESHADOWING_COMMENTS = {
    "foreshadowing_uuid": "伏笔实体 UUID（作品记忆覆盖层用）",
    "summary": "伏笔内容摘要（状态转移时的快照）",
    "old_status": "pending/paid_off/dropped/none（none=首次记录）",
    "new_status": "pending/paid_off/dropped",
    "triggered_by": "llm_extraction|manual",
    "chapter_number": "触发本次状态转移的章节序号（nullable=全量构建时可能无法对应）",
    "transition_reason": "转移理由/LLM 给出的判断依据",
}


def upgrade() -> None:
    op.drop_index("ix_stories_style_template", table_name="stories")
    for column, comment in _FORESHADOWING_COMMENTS.items():
        op.alter_column("foreshadowing_transitions", column, comment=comment)


def downgrade() -> None:
    for column in _FORESHADOWING_COMMENTS:
        op.alter_column("foreshadowing_transitions", column, comment=None)
    op.create_index("ix_stories_style_template", "stories", ["style_template_id"])
