"""Normalize quoted LLM protocol values and repair the column default.

Revision ID: 0c7d9e4a2b61
Revises: f9a7b3c2d1e5
Create Date: 2026-07-31
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0c7d9e4a2b61"
down_revision: str | None = "f9a7b3c2d1e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite 不支持 ALTER COLUMN SET DEFAULT，跳过（schema 默认值由模型层保证）
    if op.get_bind().dialect.name != "sqlite":
        op.alter_column(
            "llm_endpoints",
            "protocol",
            existing_type=sa.String(length=20),
            existing_nullable=False,
            server_default=sa.text("'openai'"),
        )

    endpoints = sa.table(
        "llm_endpoints",
        sa.column("id", sa.Integer),
        sa.column("protocol", sa.String(length=20)),
    )
    bind = op.get_bind()
    rows = bind.execute(sa.select(endpoints.c.id, endpoints.c.protocol)).mappings().all()
    for row in rows:
        raw = str(row["protocol"] or "").strip()
        normalized = raw
        for _ in range(2):
            if len(normalized) >= 2 and normalized[0] == normalized[-1] and normalized[0] in {"'", '"'}:
                normalized = normalized[1:-1].strip()
            else:
                break
        normalized = normalized.lower()
        if normalized in {"openai", "anthropic"} and normalized != raw:
            bind.execute(
                sa.update(endpoints)
                .where(endpoints.c.id == row["id"])
                .values(protocol=normalized)
            )


def downgrade() -> None:
    # Normalized data remains valid. Removing the default avoids reintroducing
    # the quoted literal that this migration repairs.
    if op.get_bind().dialect.name != "sqlite":
        op.alter_column(
            "llm_endpoints",
            "protocol",
            existing_type=sa.String(length=20),
            existing_nullable=False,
            server_default=None,
        )
