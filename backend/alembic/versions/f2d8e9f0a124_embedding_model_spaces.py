"""Prevent comparisons between different embedding coordinate spaces."""
from alembic import op
import sqlalchemy as sa

revision = "f2d8e9f0a124"
down_revision = "f1c7d8e9a013"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("analyzer_chapter_embeddings", "analyzer_entity_embeddings"):
        op.add_column(table, sa.Column("embedding_space_id", sa.String(64), nullable=True))


def downgrade():
    for table in ("analyzer_entity_embeddings", "analyzer_chapter_embeddings"):
        op.drop_column(table, "embedding_space_id")
