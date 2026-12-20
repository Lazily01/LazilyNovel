"""drop dead tables (foreshadowing_transitions, analyzer_world_structure_overrides)

Revision ID: b3c7d9e1f2a4
Revises: d9b4c1e6a8f3
Create Date: 2026-09-20

两张表都是**空表**且**已无任何代码引用**（逐个核实过，不是启发式判断）：

- `foreshadowing_transitions`：0 处代码引用。它的写入方随被移除的 Graphiti/Neo4j 栈
  一起消失（`foreshadowing_transitions_id_seq.last_value=91` 证明历史上被写过 91 行，
  备份 `var/backups/pre_jsonb_backup_20260904.sql:7136` 的 COPY 块为空 = 行已被删）。
  伏笔状态流转现改为**从 chapter_facts 派生**（`memory_facts.get_foreshadowing_transitions`），
  不再需要这张表。
- `analyzer_world_structure_overrides`：0 行；其编辑 UI 已归档（世界观编辑器），
  只剩 API 与 store —— 「没有 UI 的写入口」，本次一并删。

两表均为空，drop 无数据损失。降级时会重建空表结构。
"""
from alembic import op
import sqlalchemy as sa

revision = "b3c7d9e1f2a4"
down_revision = "d9b4c1e6a8f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("foreshadowing_transitions")
    op.drop_table("analyzer_world_structure_overrides")


def downgrade() -> None:
    # 只重建最小可用结构（原模型已归档到 archive/db-dead-2026-09-20/，
    # 需要完整列时按那份 schema 补）
    op.create_table(
        "foreshadowing_transitions",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("story_id", sa.Integer, sa.ForeignKey("stories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("foreshadowing_uuid", sa.String(64), nullable=False),
        sa.Column("summary", sa.Text, nullable=False, server_default=""),
        sa.Column("old_status", sa.String(20), nullable=False),
        sa.Column("new_status", sa.String(20), nullable=False),
        sa.Column("triggered_by", sa.String(20), nullable=False, server_default="llm_extraction"),
        sa.Column("chapter_number", sa.Integer, nullable=True),
        sa.Column("transition_reason", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "analyzer_world_structure_overrides",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("novel_id", sa.String(64), nullable=False),
        sa.Column("loc_type", sa.String(32), nullable=False),
        sa.Column("loc_key", sa.String(255), nullable=False),
        sa.Column("tier", sa.String(32), nullable=True),
        sa.Column("parent", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
