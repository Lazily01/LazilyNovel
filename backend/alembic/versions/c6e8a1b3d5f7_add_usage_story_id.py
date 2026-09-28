"""Associate book-level model usage with a story.

Revision ID: c6e8a1b3d5f7
Revises: b8f3d1a6c2e9

Only rows already linked to a chapter can be backfilled reliably. Unattributed
historical calls remain NULL; timestamps are not evidence of ownership.
"""

import sqlalchemy as sa
from alembic import op

revision = "c6e8a1b3d5f7"
down_revision = "b8f3d1a6c2e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("usage_logs", sa.Column("story_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_usage_logs_story_id_stories", "usage_logs", "stories",
        ["story_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_usage_logs_story_id", "usage_logs", ["story_id"])
    op.execute(sa.text(
        "UPDATE usage_logs AS usage SET story_id = chapter.story_id "
        "FROM chapters AS chapter WHERE usage.chapter_id = chapter.id"
    ))


def downgrade() -> None:
    op.drop_index("ix_usage_logs_story_id", table_name="usage_logs")
    op.drop_constraint("fk_usage_logs_story_id_stories", "usage_logs", type_="foreignkey")
    op.drop_column("usage_logs", "story_id")
