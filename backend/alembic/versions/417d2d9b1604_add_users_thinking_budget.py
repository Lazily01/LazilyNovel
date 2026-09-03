"""add users.thinking_budget

Revision ID: 417d2d9b1604
Revises: d5e9f7a2c3b1
Create Date: 2026-09-03 11:53:37.110510

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '417d2d9b1604'
down_revision: Union[str, None] = 'd5e9f7a2c3b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'users',
        sa.Column('thinking_budget', sa.Integer(), nullable=False, server_default='2048'),
    )


def downgrade() -> None:
    op.drop_column('users', 'thinking_budget')
