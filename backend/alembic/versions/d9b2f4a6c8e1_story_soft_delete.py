"""stories.deleted_at：删除先入回收站，可恢复

Revision ID: d9b2f4a6c8e1
Revises: b5a1c9e3f7d2
Create Date: 2026-10-29
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d9b2f4a6c8e1"
down_revision = "b5a1c9e3f7d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("stories", sa.Column("deleted_at", sa.DateTime(), nullable=True))
    op.create_index("ix_stories_deleted_at", "stories", ["deleted_at"])


def downgrade() -> None:
    op.drop_index("ix_stories_deleted_at", table_name="stories")
    op.drop_column("stories", "deleted_at")
