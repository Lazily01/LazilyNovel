"""Keep extraction diagnostics separate from narrative facts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "f3e9f0a1b235"
down_revision = "f2d8e9f0a124"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("analyzer_chapter_facts", sa.Column("extraction_trace", JSONB(), nullable=True))


def downgrade():
    op.drop_column("analyzer_chapter_facts", "extraction_trace")
