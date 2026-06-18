"""add_foreshadowing_transitions

Revision ID: a1b2c3d4e5f6
Revises: 57d4074b3533
Create Date: 2026-06-19 01:42:00.000000

伏笔状态转移独立持久化：不再依赖 LLM 重抽来判断状态变化。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = '57d4074b3533'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'foreshadowing_transitions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('story_id', sa.Integer(), nullable=False),
        sa.Column('foreshadowing_uuid', sa.String(64), nullable=False),
        sa.Column('summary', sa.Text(), nullable=False, server_default=''),
        sa.Column('old_status', sa.String(20), nullable=False),
        sa.Column('new_status', sa.String(20), nullable=False),
        sa.Column('triggered_by', sa.String(20), nullable=False, server_default='llm_extraction'),
        sa.Column('chapter_number', sa.Integer(), nullable=True),
        sa.Column('transition_reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(CURRENT_TIMESTAMP)')),
        sa.ForeignKeyConstraint(['story_id'], ['stories.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_foreshadowing_transitions_story_id', 'foreshadowing_transitions', ['story_id'])
    op.create_index('ix_foreshadowing_transitions_uuid', 'foreshadowing_transitions', ['foreshadowing_uuid'])


def downgrade() -> None:
    op.drop_index('ix_foreshadowing_transitions_uuid', table_name='foreshadowing_transitions')
    op.drop_index('ix_foreshadowing_transitions_story_id', table_name='foreshadowing_transitions')
    op.drop_table('foreshadowing_transitions')
