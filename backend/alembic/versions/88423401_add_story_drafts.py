"""add story_drafts

Revision ID: 88423401
Revises: 417d2d9b1604
Create Date: 2026-09-03

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '88423401'
down_revision: Union[str, None] = '417d2d9b1604'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'story_drafts',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(length=30), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('story_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_story_drafts_user_id', 'story_drafts', ['user_id'])
    op.create_index('ix_story_drafts_user_updated', 'story_drafts', ['user_id', 'updated_at'])


def downgrade() -> None:
    op.drop_index('ix_story_drafts_user_updated', table_name='story_drafts')
    op.drop_index('ix_story_drafts_user_id', table_name='story_drafts')
    op.drop_table('story_drafts')
