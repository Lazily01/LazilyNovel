"""Keep semantic retrieval tied to the exact chapter source version."""
from alembic import op
import sqlalchemy as sa

revision = "f1c7d8e9a013"
down_revision = "e0b6c7d8a902"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("analyzer_chapter_embeddings", sa.Column("source_digest", sa.String(64), nullable=True))
    op.add_column("analyzer_entity_embeddings", sa.Column("source_chapter", sa.Integer(), nullable=True))
    op.add_column("analyzer_entity_embeddings", sa.Column("source_digest", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("analyzer_entity_embeddings", "source_digest")
    op.drop_column("analyzer_entity_embeddings", "source_chapter")
    op.drop_column("analyzer_chapter_embeddings", "source_digest")
