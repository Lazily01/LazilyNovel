"""Preserve paid chapter facts and failed-review candidates for recovery."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "f4a0b1c2d346"
down_revision = "f3e9f0a1b235"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("analyzer_chapter_fact_revisions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("novel_id", sa.Text(), sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chapter_id", sa.BigInteger(), sa.ForeignKey("analyzer_chapters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, server_default="backup"),
        sa.Column("source_digest", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("snapshot_json", postgresql.JSONB(), nullable=False),
        sa.Column("origin_task_id", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("novel_id", "chapter_id", "kind", "fingerprint", name="uq_analyzer_fact_revision_snapshot"))
    op.create_index("ix_analyzer_fact_revisions_chapter", "analyzer_chapter_fact_revisions", ["novel_id", "chapter_id", "created_at"])


def downgrade():
    op.drop_index("ix_analyzer_fact_revisions_chapter", table_name="analyzer_chapter_fact_revisions")
    op.drop_table("analyzer_chapter_fact_revisions")
