"""add fk indexes: usage_logs.chapter_id, stories.style_template_id

FK 列补索引（MUST-6）：Postgres 外键不自动建索引，
- usage_logs.chapter_id：章节删除时 ondelete SET NULL 需要反查子行，配额统计按章关联也走它
- stories.style_template_id：模板被删时 ondelete SET NULL 反查 + 模板社区按模板找书

Revision ID: e6c1a9d4f2b7
Revises: a7f3e9d2c1b5
Create Date: 2026-09-02
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "e6c1a9d4f2b7"
down_revision: Union[str, None] = "a7f3e9d2c1b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_usage_logs_chapter_id"), "usage_logs", ["chapter_id"], unique=False
    )
    op.create_index(
        op.f("ix_stories_style_template_id"), "stories", ["style_template_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_stories_style_template_id"), table_name="stories")
    op.drop_index(op.f("ix_usage_logs_chapter_id"), table_name="usage_logs")
