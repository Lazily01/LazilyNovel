"""add chapters.word_count cache column + backfill

章节字数冗余列（MUST-5，书架性能修复的地基）：
- chapters.word_count INTEGER NULL：剥 HTML 后的纯文本字符数（口径唯一来源
  app.services.chapter_text.count_content_words），NULL=未回填。
- 数据回填：按 id 分批（每批 500 行）游标式推进，逐行 Python 计算后 executemany
  更新——空表零行直接跳过，大表不会一次性把全部正文载入内存。
- 写入路径（routers/chapters.py 保存/替换/恢复）此后同步维护该列；
  书架侧用 story_service.get_word_count_aggregate SUM 聚合，替代拉全文逐章剥 HTML。

Revision ID: d4a8b6c3e9f1
Revises: c9f4e2a7b1d8
Create Date: 2026-09-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d4a8b6c3e9f1"
down_revision: Union[str, None] = "c9f4e2a7b1d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BATCH_SIZE = 500


def _backfill_word_count() -> None:
    # 延迟 import：复用业务层唯一的剥 HTML 口径，避免迁移与运行时字数漂移
    from app.services.chapter_text import count_content_words

    bind = op.get_bind()
    last_id = 0
    while True:
        rows = bind.execute(
            sa.text(
                "SELECT id, novel_content FROM chapters "
                "WHERE id > :last_id ORDER BY id LIMIT :limit"
            ),
            {"last_id": last_id, "limit": BATCH_SIZE},
        ).fetchall()
        if not rows:
            break
        bind.execute(
            sa.text("UPDATE chapters SET word_count = :wc WHERE id = :id"),
            [{"id": row.id, "wc": count_content_words(row.novel_content)} for row in rows],
        )
        last_id = rows[-1].id


def upgrade() -> None:
    op.add_column("chapters", sa.Column("word_count", sa.Integer(), nullable=True))
    _backfill_word_count()


def downgrade() -> None:
    op.drop_column("chapters", "word_count")
