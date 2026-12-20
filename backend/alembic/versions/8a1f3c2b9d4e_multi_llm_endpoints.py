"""multi llm endpoints

Revision ID: 8a1f3c2b9d4e
Revises: c44c6fdee732
Create Date: 2026-05-26 19:58:00.000000

把单字段 user.text_provider/base_url/model/api_key_text_enc 等迁移到 llm_endpoints 表，
支持每个用户配置任意多个 OpenAI 兼容端点。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.sql import column, table


revision: str = '8a1f3c2b9d4e'
down_revision: Union[str, None] = 'c44c6fdee732'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 旧 provider 字符串 → 新端点 (name, base_url) 的映射。
# api key/model 由用户自己填的为准；provider 没填 base_url 时用平台默认值（dev fallback）。
_PROVIDER_PRESETS = {
    "deepseek": ("DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
    "qwen": ("通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
}


def upgrade() -> None:
    # 1) 建新表
    op.create_table(
        'llm_endpoints',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.Enum('text', 'image', name='llm_endpoint_kind'), nullable=False),
        sa.Column('name', sa.String(length=60), nullable=False),
        sa.Column('base_url', sa.String(length=255), nullable=False),
        sa.Column('model', sa.String(length=120), nullable=False),
        sa.Column('api_key_enc', sa.LargeBinary(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('FALSE')),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_llm_endpoints_user_id', 'llm_endpoints', ['user_id'], unique=False)
    op.create_index('ix_llm_endpoints_kind', 'llm_endpoints', ['kind'], unique=False)
    op.create_index('ix_llm_endpoints_user_kind', 'llm_endpoints', ['user_id', 'kind'], unique=False)
    op.create_index('ix_llm_endpoints_user_kind_sort', 'llm_endpoints', ['user_id', 'kind', 'sort_order'], unique=False)

    # 2) 数据迁移：从 users 旧字段读出来插入 llm_endpoints
    bind = op.get_bind()
    users = sa.Table(
        'users',
        sa.MetaData(),
        sa.Column('id', sa.Integer),
        sa.Column('text_provider', sa.String),
        sa.Column('text_base_url', sa.String),
        sa.Column('text_model', sa.String),
        sa.Column('api_key_text_enc', sa.LargeBinary),
        sa.Column('image_model', sa.String),
        sa.Column('api_key_image_enc', sa.LargeBinary),
    )
    rows = bind.execute(sa.select(users)).mappings().all()

    inserts = []
    for row in rows:
        user_id = row['id']

        # text 端点
        text_key = row['api_key_text_enc']
        if text_key:
            provider = (row['text_provider'] or 'deepseek').lower()
            base_url = (row['text_base_url'] or '').strip().rstrip('/')
            model = (row['text_model'] or '').strip()
            if provider == 'custom':
                name = '自定义模型'
                if not base_url or not model:
                    # custom 但配置不全，跳过（无法迁移）
                    continue
            else:
                preset = _PROVIDER_PRESETS.get(provider, _PROVIDER_PRESETS['deepseek'])
                name = preset[0]
                if not base_url:
                    base_url = preset[1]
                if not model:
                    model = preset[2]
            inserts.append({
                'user_id': user_id,
                'kind': 'text',
                'name': name,
                'base_url': base_url,
                'model': model,
                'api_key_enc': text_key,
                'is_active': True,
                'sort_order': 0,
            })

        # image 端点
        image_key = row['api_key_image_enc']
        if image_key:
            inserts.append({
                'user_id': user_id,
                'kind': 'image',
                'name': '图像服务',
                'base_url': 'https://api.duojie.games/v1',
                'model': (row['image_model'] or 'gpt-image-2').strip(),
                'api_key_enc': image_key,
                'is_active': True,
                'sort_order': 0,
            })

    if inserts:
        endpoints = sa.Table(
            'llm_endpoints',
            sa.MetaData(),
            sa.Column('user_id', sa.Integer),
            sa.Column('kind', sa.String),
            sa.Column('name', sa.String),
            sa.Column('base_url', sa.String),
            sa.Column('model', sa.String),
            sa.Column('api_key_enc', sa.LargeBinary),
            sa.Column('is_active', sa.Boolean),
            sa.Column('sort_order', sa.Integer),
        )
        bind.execute(sa.insert(endpoints), inserts)

    # 3) 删 users 表上的旧字段（SQLite 用 batch_alter_table 才能 drop column）
    with op.batch_alter_table('users') as batch:
        batch.drop_column('api_key_text_enc')
        batch.drop_column('api_key_image_enc')
        batch.drop_column('text_provider')
        batch.drop_column('text_base_url')
        batch.drop_column('text_model')
        batch.drop_column('image_provider')
        batch.drop_column('image_model')


def downgrade() -> None:
    # 还原 users 旧字段
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('api_key_text_enc', sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column('api_key_image_enc', sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column('text_provider', sa.String(length=20), nullable=True))
        batch.add_column(sa.Column('text_base_url', sa.String(length=255), nullable=True))
        batch.add_column(sa.Column('text_model', sa.String(length=80), nullable=True))
        batch.add_column(sa.Column('image_provider', sa.String(length=20), nullable=True))
        batch.add_column(sa.Column('image_model', sa.String(length=80), nullable=True))

    # 把 endpoints 里 is_active=true 的回填到 users
    bind = op.get_bind()
    endpoints = sa.Table(
        'llm_endpoints',
        sa.MetaData(),
        sa.Column('id', sa.Integer),
        sa.Column('user_id', sa.Integer),
        sa.Column('kind', sa.String),
        sa.Column('base_url', sa.String),
        sa.Column('model', sa.String),
        sa.Column('api_key_enc', sa.LargeBinary),
        sa.Column('is_active', sa.Boolean),
    )
    users = sa.Table(
        'users',
        sa.MetaData(),
        sa.Column('id', sa.Integer),
        sa.Column('text_provider', sa.String),
        sa.Column('text_base_url', sa.String),
        sa.Column('text_model', sa.String),
        sa.Column('api_key_text_enc', sa.LargeBinary),
        sa.Column('image_model', sa.String),
        sa.Column('api_key_image_enc', sa.LargeBinary),
    )

    rows = bind.execute(
        sa.select(endpoints).where(endpoints.c.is_active.is_(True))
    ).mappings().all()
    for row in rows:
        if row['kind'] == 'text':
            bind.execute(
                sa.update(users).where(users.c.id == row['user_id']).values(
                    text_provider='custom',
                    text_base_url=row['base_url'],
                    text_model=row['model'],
                    api_key_text_enc=row['api_key_enc'],
                )
            )
        else:
            bind.execute(
                sa.update(users).where(users.c.id == row['user_id']).values(
                    image_model=row['model'],
                    api_key_image_enc=row['api_key_enc'],
                )
            )

    op.drop_index('ix_llm_endpoints_user_kind_sort', table_name='llm_endpoints')
    op.drop_index('ix_llm_endpoints_user_kind', table_name='llm_endpoints')
    op.drop_index('ix_llm_endpoints_kind', table_name='llm_endpoints')
    op.drop_index('ix_llm_endpoints_user_id', table_name='llm_endpoints')
    op.drop_table('llm_endpoints')
