"""Group existing model IDs under typed service connections, preserving endpoint IDs."""
from alembic import op
import sqlalchemy as sa

revision = 'd9a4b2c6e801'
down_revision = 'c8f3d2e1a901'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('llm_services',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(60), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('base_url', sa.String(255), nullable=False),
        sa.Column('api_key_enc', sa.LargeBinary(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False, server_default='1'))
    op.create_index('ix_llm_services_user_id', 'llm_services', ['user_id'])
    op.add_column('llm_endpoints', sa.Column('service_id', sa.Integer(), sa.ForeignKey('llm_services.id', ondelete='RESTRICT'), nullable=True))
    op.create_index('ix_llm_endpoints_service_id', 'llm_endpoints', ['service_id'])
    db = op.get_bind()
    from app.core.security import decode_secret_safe
    rows = db.execute(sa.text('SELECT id,user_id,kind,name,base_url,api_key_enc FROM llm_endpoints ORDER BY sort_order,id')).mappings().all()
    groups = {}
    for row in rows:
        secret = decode_secret_safe(bytes(row['api_key_enc']))
        # Undecryptable credentials must never merge on an empty value.
        identity = (row['user_id'], row['kind'], row['base_url'].rstrip('/'), secret if secret else ('unreadable', row['id']))
        sid = groups.get(identity)
        if sid is None:
            sid = db.execute(sa.text('INSERT INTO llm_services (user_id,name,kind,base_url,api_key_enc) VALUES (:user_id,:name,:kind,:base_url,:api_key_enc) RETURNING id'), dict(row)).scalar_one()
            groups[identity] = sid
        db.execute(sa.text('UPDATE llm_endpoints SET service_id=:sid, api_key_enc=:empty WHERE id=:id'), {'sid':sid,'id':row['id'],'empty':b''})
    # No activation toggle: the first model in each type is the fallback.
    db.execute(sa.text('UPDATE llm_endpoints SET is_active=false'))
    db.execute(sa.text('UPDATE llm_endpoints SET is_active=true WHERE id IN (SELECT id FROM (SELECT id, row_number() OVER (PARTITION BY user_id,kind ORDER BY sort_order,id) AS n FROM llm_endpoints) ranked WHERE n=1)'))


def downgrade():
    db = op.get_bind()
    db.execute(sa.text('UPDATE llm_endpoints SET base_url=s.base_url, api_key_enc=s.api_key_enc FROM llm_services s WHERE llm_endpoints.service_id=s.id'))
    op.drop_index('ix_llm_endpoints_service_id', table_name='llm_endpoints')
    op.drop_column('llm_endpoints','service_id')
    op.drop_table('llm_services')
