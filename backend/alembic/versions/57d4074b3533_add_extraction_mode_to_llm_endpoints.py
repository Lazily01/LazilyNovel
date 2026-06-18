"""add_extraction_mode_to_llm_endpoints

Revision ID: 57d4074b3533
Revises: d7e5f1a3c8b2
Create Date: 2026-06-07 22:12:37.805636

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '57d4074b3533'
down_revision: Union[str, None] = 'd7e5f1a3c8b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('llm_endpoints') as batch_op:
        batch_op.add_column(sa.Column('extraction_mode', sa.String(length=20), server_default='json_schema', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('llm_endpoints') as batch_op:
        batch_op.drop_column('extraction_mode')
    # ### end Alembic commands ###
