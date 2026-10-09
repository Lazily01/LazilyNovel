"""Persist the model selected for each conversation turn."""
from alembic import op
import sqlalchemy as sa
revision = "c8f3d2e1a901"
down_revision = "b7e2c9d4a1f0"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("conversation_turns", sa.Column("endpoint_id", sa.Integer(), nullable=True))

def downgrade():
    op.drop_column("conversation_turns", "endpoint_id")
