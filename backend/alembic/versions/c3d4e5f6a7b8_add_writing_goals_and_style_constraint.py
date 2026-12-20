"""add_writing_goals_and_style_constraint

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-07-23 10:00:00.000000

写作目标表 + stories.style_constraint 字段。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ─── writing_goals ─────────────────────────────────
    op.create_table(
        'writing_goals',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('daily_chars_target', sa.Integer(), nullable=False, server_default='1000'),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('TRUE')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('(CURRENT_TIMESTAMP)')),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_writing_goals_user_id', 'writing_goals', ['user_id'], unique=True)

    # ─── stories.style_constraint ──────────────────────
    op.add_column('stories', sa.Column('style_constraint', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('stories', 'style_constraint')
    op.drop_table('writing_goals')
