"""script outline progress

Revision ID: 80e0a389c7e8
Revises: 6f1a2b3c4d5e
Create Date: 2026-08-26 17:52:35.470870

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '80e0a389c7e8'
down_revision: Union[str, None] = '6f1a2b3c4d5e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'script_outlines',
        sa.Column('progress', sa.Integer(), nullable=False, server_default='0'),
    )


def downgrade() -> None:
    op.drop_column('script_outlines', 'progress')
