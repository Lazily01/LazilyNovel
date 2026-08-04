"""add_general_drafts_and_writing_logs

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-07-22 10:00:00.000000

通用写作草稿持久化 + 每日写作量日志。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ─── general_drafts ────────────────────────────────
    op.create_table(
        'general_drafts',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('template_key', sa.String(40), nullable=False),
        sa.Column('title', sa.String(255), nullable=False, server_default='未命名草稿'),
        sa.Column('content_html', sa.Text(), nullable=True, server_default=''),
        sa.Column('word_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(CURRENT_TIMESTAMP)')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('(CURRENT_TIMESTAMP)')),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'template_key', name='uq_general_drafts_user_template'),
    )
    op.create_index('ix_general_drafts_user_id', 'general_drafts', ['user_id'])
    op.create_index('ix_general_drafts_user_updated', 'general_drafts', ['user_id', sa.text('updated_at DESC')])

    # ─── writing_logs ──────────────────────────────────
    op.create_table(
        'writing_logs',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('chars_written', sa.Integer(), nullable=False, server_default='0'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'date', name='uq_writing_logs_user_date'),
    )
    op.create_index('ix_writing_logs_user_id', 'writing_logs', ['user_id'])
    op.create_index('ix_writing_logs_date', 'writing_logs', ['date'])


def downgrade() -> None:
    op.drop_table('writing_logs')
    op.drop_table('general_drafts')
