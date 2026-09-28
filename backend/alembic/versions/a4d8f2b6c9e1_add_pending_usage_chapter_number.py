"""Keep chapter usage attributable while the chapter is being generated.

Revision ID: a4d8f2b6c9e1
Revises: c6e8a1b3d5f7

Only new calls can be staged reliably. Historical story-level calls without a
chapter id are left untouched rather than guessed from timestamps.
"""

import sqlalchemy as sa
from alembic import op

revision = "a4d8f2b6c9e1"
down_revision = "c6e8a1b3d5f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("usage_logs", sa.Column("pending_chapter_number", sa.Integer(), nullable=True))
    op.create_index(
        "ix_usage_logs_story_pending_chapter",
        "usage_logs", ["story_id", "pending_chapter_number"],
    )


def downgrade() -> None:
    op.drop_index("ix_usage_logs_story_pending_chapter", table_name="usage_logs")
    op.drop_column("usage_logs", "pending_chapter_number")
