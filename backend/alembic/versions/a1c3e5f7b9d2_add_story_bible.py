"""add stories.bible

Revision ID: a1c3e5f7b9d2
Revises: d9b2f4a6c8e1
Create Date: 2026-11-04

建书访谈（懒懒问、作者答）攒下的故事圣经：主角 / 动机 / 核心冲突 / 开场钩子。
原本只在弹窗 state 里活着，一关就丢，写手起稿时无从注入 —— 落到故事行上。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a1c3e5f7b9d2"
down_revision: str | None = "d9b2f4a6c8e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("stories", sa.Column("bible", postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("stories", "bible")
