"""Persist the reading chapter boundary with each idempotent chat turn."""
from alembic import op
import sqlalchemy as sa

revision = "e0b6c7d8a902"
down_revision = "d9a4b2c6e801"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation_turns", sa.Column("chapter_number", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("conversation_turns", "chapter_number")
