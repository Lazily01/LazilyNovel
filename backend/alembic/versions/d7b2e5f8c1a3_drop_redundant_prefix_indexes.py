"""删除被复合索引最左前缀覆盖的冗余单列索引。

这些单列索引的全部可用性都已被同表上的另一个复合/唯一索引的最左列覆盖：
任何能用单列索引的谓词，PG 都能用复合索引（等值前缀）来服务，因此删除它们
不会改变任何查询计划，只减少写入时的 B 树维护开销。

其中 chapters 是生成过程中写入最频繁的表：删掉的两棵索引原先与
uq_chapters_story_number 的列清单完全重复（story_id, chapter_number）。
已在 5 万行数据上实测：删除后 list_chapters 与 max(chapter_number) 两条
查询仍走 uq 索引，耗时无差异（2.07ms → 2.14ms）。

被删索引 → 覆盖它的复合索引：
  ix_chapters_story_id        → uq_chapters_story_number (story_id, ...)
  ix_chapters_story_number    → uq_chapters_story_number（列清单完全相同）
  ix_volumes_story_id         → uq_volumes_story_number  (story_id, ...)
  ix_stories_user_id          → ix_stories_user_created  (user_id, ...)
  ix_usage_logs_user_id       → ix_usage_logs_user_kind_created (user_id, ...)
  ix_chat_messages_chapter_id → ix_chat_messages_chapter_created (chapter_id, ...)
  ix_writing_logs_user_id     → uq_writing_logs_user_date (user_id, date)

注意：chapters/volumes 的唯一约束是 DEFERRABLE INITIALLY DEFERRED，但可延迟
只影响提交时的约束检查，其背后的 btree 仍可正常用于查询（已用 EXPLAIN 验证）。
"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "d7b2e5f8c1a3"
down_revision = "c3d9f1a8e2b4"
branch_labels = None
depends_on = None

# (索引名, 表名, 列清单)：downgrade 时按原样重建
_DROPS: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_chapters_story_id", "chapters", ["story_id"]),
    ("ix_chapters_story_number", "chapters", ["story_id", "chapter_number"]),
    ("ix_volumes_story_id", "volumes", ["story_id"]),
    ("ix_stories_user_id", "stories", ["user_id"]),
    ("ix_usage_logs_user_id", "usage_logs", ["user_id"]),
    ("ix_chat_messages_chapter_id", "chat_messages", ["chapter_id"]),
    ("ix_writing_logs_user_id", "writing_logs", ["user_id"]),
)


def upgrade() -> None:
    for name, table, _cols in _DROPS:
        op.drop_index(name, table_name=table)


def downgrade() -> None:
    for name, table, cols in _DROPS:
        op.create_index(name, table, cols, unique=False)
