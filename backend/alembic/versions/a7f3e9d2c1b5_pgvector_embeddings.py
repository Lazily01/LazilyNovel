"""add pgvector embedding tables (retire ChromaDB)

Revision ID: a7f3e9d2c1b5
Revises: f1a2b3c4d5e6
Create Date: 2026-08-27

向量存储统一到 Postgres（pgvector 扩展）：
- analyzer_chapter_embeddings：章节文本 + 事实摘要向量（语义检索写作上下文/分析问答）
- analyzer_entity_embeddings：实体描述向量（角色/地点/概念/组织）
ChromaDB 退役；embedding_service 改为读写这两张表。
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7f3e9d2c1b5"
down_revision: str | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS analyzer_chapter_embeddings (
            novel_id VARCHAR(16) NOT NULL,
            chapter_num INTEGER NOT NULL,
            doc TEXT NOT NULL,
            embedding vector(1024),
            updated_at TIMESTAMP NOT NULL DEFAULT now(),
            PRIMARY KEY (novel_id, chapter_num)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS analyzer_entity_embeddings (
            novel_id VARCHAR(16) NOT NULL,
            eid VARCHAR(120) NOT NULL,
            name VARCHAR(120) NOT NULL,
            type VARCHAR(20) NOT NULL,
            first_chapter INTEGER,
            doc TEXT NOT NULL,
            embedding vector(1024),
            updated_at TIMESTAMP NOT NULL DEFAULT now(),
            PRIMARY KEY (novel_id, eid)
        )
        """
    )
    # 余弦检索索引（HNSW）：万级向量下毫秒级召回
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chapter_emb_cosine "
        "ON analyzer_chapter_embeddings USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_entity_emb_cosine "
        "ON analyzer_entity_embeddings USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS analyzer_entity_embeddings")
    op.execute("DROP TABLE IF EXISTS analyzer_chapter_embeddings")
