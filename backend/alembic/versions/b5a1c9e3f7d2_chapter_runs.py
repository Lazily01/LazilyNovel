"""chapter_runs：每章一次写作运行的阶段/预算账本

Revision ID: b5a1c9e3f7d2
Revises: f4a0b1c2d346
Create Date: 2026-10-29
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b5a1c9e3f7d2"
down_revision = "f4a0b1c2d346"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chapter_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column(
            "story_id", sa.Integer(),
            sa.ForeignKey("stories.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("chapter_number", sa.Integer(), nullable=False),
        sa.Column("intent", sa.String(length=32), nullable=False, server_default="write"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="running"),
        sa.Column("stages", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("budget", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("canon_version", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_chapter_runs_run_id", "chapter_runs", ["run_id"], unique=True)
    op.create_index("ix_chapter_runs_story_id", "chapter_runs", ["story_id"])
    op.create_index("ix_chapter_runs_chapter_number", "chapter_runs", ["chapter_number"])
    op.create_index("ix_chapter_runs_status", "chapter_runs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_chapter_runs_status", table_name="chapter_runs")
    op.drop_index("ix_chapter_runs_chapter_number", table_name="chapter_runs")
    op.drop_index("ix_chapter_runs_story_id", table_name="chapter_runs")
    op.drop_index("ix_chapter_runs_run_id", table_name="chapter_runs")
    op.drop_table("chapter_runs")
