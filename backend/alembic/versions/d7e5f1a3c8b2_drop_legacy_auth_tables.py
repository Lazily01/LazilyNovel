"""drop legacy auth tables & cleanup user columns for single-user mode

Revision ID: d7e5f1a3c8b2
Revises: 8a1f3c2b9d4e
Create Date: 2026-05-31 19:48:00.000000

删除不再使用的登录相关表和字段：
- audit_logs, invite_codes, refresh_tokens 表
- users 表中的限流/登录审计字段
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd7e5f1a3c8b2'
down_revision: Union[str, None] = '8a1f3c2b9d4e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1) 删除不再使用的表
    op.drop_table('audit_logs')
    op.drop_table('invite_codes')
    op.drop_table('refresh_tokens')

    # 2) 删除 users 表中已从模型移除的字段（SQLite 需 batch_alter_table）
    with op.batch_alter_table('users') as batch:
        batch.drop_column('daily_text_tokens_limit')
        batch.drop_column('daily_image_count_limit')
        batch.drop_column('storage_quota_mb')
        batch.drop_column('last_login_at')
        batch.drop_column('last_login_ip')
        batch.drop_column('failed_login_count')
        batch.drop_column('locked_until')


def downgrade() -> None:
    # 还原 users 旧字段
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('daily_text_tokens_limit', sa.Integer(), nullable=False, server_default='50000'))
        batch.add_column(sa.Column('daily_image_count_limit', sa.Integer(), nullable=False, server_default='100'))
        batch.add_column(sa.Column('storage_quota_mb', sa.Integer(), nullable=False, server_default='500'))
        batch.add_column(sa.Column('last_login_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('last_login_ip', sa.String(length=64), nullable=True))
        batch.add_column(sa.Column('failed_login_count', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('locked_until', sa.DateTime(), nullable=True))

    # 还原旧表
    op.create_table('refresh_tokens',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('jti', sa.String(length=64), nullable=False),
        sa.Column('token_hash', sa.String(length=128), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('revoked_at', sa.DateTime(), nullable=True),
        sa.Column('user_agent', sa.String(length=255), nullable=True),
        sa.Column('ip', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index(op.f('ix_refresh_tokens_expires_at'), 'refresh_tokens', ['expires_at'], unique=False)
    op.create_index(op.f('ix_refresh_tokens_jti'), 'refresh_tokens', ['jti'], unique=True)
    op.create_index('ix_refresh_tokens_user_active', 'refresh_tokens', ['user_id', 'revoked_at'], unique=False)
    op.create_index(op.f('ix_refresh_tokens_user_id'), 'refresh_tokens', ['user_id'], unique=False)

    op.create_table('invite_codes',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('code', sa.String(length=32), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('used_by', sa.Integer(), nullable=True),
        sa.Column('max_uses', sa.Integer(), nullable=False),
        sa.Column('used_count', sa.Integer(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('disabled', sa.Boolean(), nullable=False),
        sa.Column('note', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['used_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_invite_codes_code'), 'invite_codes', ['code'], unique=True)
    op.create_index(op.f('ix_invite_codes_used_by'), 'invite_codes', ['used_by'], unique=False)

    op.create_table('audit_logs',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('action', sa.String(length=40), nullable=False),
        sa.Column('target_type', sa.String(length=40), nullable=True),
        sa.Column('target_id', sa.Integer(), nullable=True),
        sa.Column('ip', sa.String(length=64), nullable=True),
        sa.Column('user_agent', sa.String(length=255), nullable=True),
        sa.Column('detail', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_audit_logs_action'), 'audit_logs', ['action'], unique=False)
    op.create_index(op.f('ix_audit_logs_created_at'), 'audit_logs', ['created_at'], unique=False)
    op.create_index(op.f('ix_audit_logs_user_id'), 'audit_logs', ['user_id'], unique=False)
