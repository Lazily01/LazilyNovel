"""analyzer 数据并入主库:SQLite → Postgres 建表。

作品分析引擎(analyzer)原本自带 SQLite(~/.ai-reader-v2/data.db),
本迁移在主应用 Postgres 中建立对应的 analyzer_* 表,随后由
scripts/migrate_analyzer_sqlite_to_pg.py 完成一次性数据搬迁。

设计要点(相对 SQLite 原始 schema 的改进):
- 统一 analyzer_ 前缀,与主应用表(stories/chapters/...)不冲突;
- analyzer_novels.story_id 直接 FK 到主应用 stories.id(镜像行),
  legacy 导入小说该列为 NULL,消除"novel_id 是不是 int"的隐式判断;
- JSON 列全部用 JSONB(fact_json / structure_json / aliases ...),
  读写不再手动 json.dumps / json.loads;
- 时间列 TIMESTAMPTZ + now(),布尔列 BOOLEAN;
- 所有外键 ON DELETE CASCADE,级联关系与 SQLite 时代一致。

Revision ID: a9e8f7c6b5d4
Revises: e1a2b3c4d5e6
Create Date: 2026-08-13
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a9e8f7c6b5d4"
down_revision = "e1a2b3c4d5e6"
branch_labels = None
depends_on = None

_JSONB_EMPTY_ARR = sa.text("'[]'::jsonb")
_JSONB_EMPTY_OBJ = sa.text("'{}'::jsonb")


def upgrade() -> None:
    # ─── 小说(镜像主应用 stories,或 legacy 导入) ─────────────
    op.create_table(
        "analyzer_novels",
        sa.Column("id", sa.Text(), primary_key=True),  # str(Story.id) 或 legacy uuid
        sa.Column(
            "story_id",
            sa.BigInteger(),
            sa.ForeignKey("stories.id", ondelete="CASCADE"),
            nullable=True,
            unique=True,
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("author", sa.Text()),
        sa.Column("file_hash", sa.Text()),
        sa.Column("total_chapters", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_words", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prescan_status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("is_sample", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("synopsis", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # ─── 章节(分析状态 + legacy 正文) ─────────────────────────
    op.create_table(
        "analyzer_chapters",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chapter_num", sa.Integer(), nullable=False),
        sa.Column("volume_num", sa.Integer()),
        sa.Column("volume_title", sa.Text()),
        sa.Column("title", sa.Text(), nullable=False),
        # 正文唯一来源是主应用 chapters 表;此列仅承载 legacy 导入小说的正文
        sa.Column("content", sa.Text()),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("analysis_status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("analyzed_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("is_excluded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("analysis_error", sa.Text()),
        sa.Column("error_type", sa.Text()),
        sa.UniqueConstraint("novel_id", "chapter_num", name="uq_analyzer_chapters_novel_num"),
    )

    # ─── 章节提取产物 ─────────────────────────────────────────
    op.create_table(
        "analyzer_chapter_facts",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.BigInteger(),
            sa.ForeignKey("analyzer_chapters.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("fact_json", postgresql.JSONB(), nullable=False),
        sa.Column("llm_model", sa.Text()),
        sa.Column("extracted_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("extraction_ms", sa.Integer()),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("cost_cny", sa.Float()),
        sa.Column("scenes_json", postgresql.JSONB()),
        sa.Column("is_truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("segment_count", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("novel_id", "chapter_id", name="uq_analyzer_facts_novel_chapter"),
    )

    # ─── 问答对话(analyzer 自有问答功能) ─────────────────────
    op.create_table(
        "analyzer_conversations",
        sa.Column("id", sa.Text(), primary_key=True),  # uuid
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "analyzer_messages",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "conversation_id",
            sa.Text(),
            sa.ForeignKey("analyzer_conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sources_json", postgresql.JSONB()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_analyzer_messages_conv_created",
        "analyzer_messages",
        ["conversation_id", "created_at"],
    )

    # ─── 用户阅读状态 / 书签 ─────────────────────────────────
    op.create_table(
        "analyzer_user_state",
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("last_chapter", sa.Integer()),
        sa.Column("scroll_position", sa.Float()),
        sa.Column("chapter_range", sa.Text()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "analyzer_bookmarks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chapter_num", sa.Integer(), nullable=False),
        sa.Column("scroll_position", sa.Float(), nullable=False, server_default="0"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # ─── 分析任务状态机 ─────────────────────────────────────
    op.create_table(
        "analyzer_analysis_tasks",
        sa.Column("id", sa.Text(), primary_key=True),  # uuid
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("chapter_start", sa.Integer(), nullable=False),
        sa.Column("chapter_end", sa.Integer(), nullable=False),
        sa.Column("current_chapter", sa.Integer()),
        sa.Column("timing_summary", postgresql.JSONB()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_analyzer_analysis_tasks_novel_status",
        "analyzer_analysis_tasks",
        ["novel_id", "status"],
    )

    # ─── 地图布局 / 用户拖动覆写 ─────────────────────────────
    op.create_table(
        "analyzer_map_layouts",
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("chapter_hash", sa.Text(), primary_key=True),
        sa.Column("layout_json", postgresql.JSONB(), nullable=False),
        sa.Column("layout_mode", sa.Text(), nullable=False, server_default="hierarchy"),
        sa.Column("terrain_path", sa.Text()),
        sa.Column("satisfaction_json", postgresql.JSONB()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "analyzer_map_user_overrides",
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("location_name", sa.Text(), primary_key=True),
        sa.Column("x", sa.Float(), nullable=False),
        sa.Column("y", sa.Float(), nullable=False),
        sa.Column("lat", sa.Float()),
        sa.Column("lng", sa.Float()),
        sa.Column("constraint_type", sa.Text(), nullable=False, server_default="position"),
        sa.Column("locked_parent", sa.Text()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # ─── 世界结构 / 分层布局 ────────────────────────────────
    op.create_table(
        "analyzer_world_structures",
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("structure_json", postgresql.JSONB(), nullable=False),
        sa.Column("source_chapters", postgresql.JSONB(), nullable=False, server_default=_JSONB_EMPTY_ARR),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "analyzer_layer_layouts",
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("layer_id", sa.Text(), primary_key=True),
        sa.Column("chapter_hash", sa.Text(), primary_key=True),
        sa.Column("layout_json", postgresql.JSONB(), nullable=False),
        sa.Column("layout_mode", sa.Text(), nullable=False, server_default="hierarchy"),
        sa.Column("terrain_path", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # ─── 世界结构 / 实体 人工覆写 ────────────────────────────
    op.create_table(
        "analyzer_world_structure_overrides",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("override_type", sa.Text(), nullable=False),
        sa.Column("override_key", sa.Text(), nullable=False),
        sa.Column("override_json", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "novel_id", "override_type", "override_key",
            name="uq_analyzer_ws_overrides_novel_type_key",
        ),
    )
    op.create_table(
        "analyzer_entity_overrides",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("override_type", sa.Text(), nullable=False),
        sa.Column("override_key", sa.Text(), nullable=False),
        sa.Column("override_json", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "novel_id", "override_type", "override_key",
            name="uq_analyzer_entity_overrides_novel_type_key",
        ),
    )

    # ─── 实体词典 ───────────────────────────────────────────
    op.create_table(
        "analyzer_entity_dictionary",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text()),
        sa.Column("frequency", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("confidence", sa.Text(), nullable=False, server_default="medium"),
        sa.Column("aliases", postgresql.JSONB(), nullable=False, server_default=_JSONB_EMPTY_ARR),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("sample_context", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("novel_id", "name", name="uq_analyzer_entity_dict_novel_name"),
    )
    op.create_index(
        "ix_analyzer_entity_dict_novel_type",
        "analyzer_entity_dictionary",
        ["novel_id", "entity_type"],
    )

    # ─── 应用设置(KV)/ 埋点 / 基准测试 ──────────────────────
    op.create_table(
        "analyzer_app_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "analyzer_usage_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=_JSONB_EMPTY_OBJ),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_analyzer_usage_events_type", "analyzer_usage_events", ["event_type"])
    op.create_index("ix_analyzer_usage_events_time", "analyzer_usage_events", ["created_at"])
    op.create_table(
        "analyzer_benchmark_records",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("context_window", sa.Integer()),
        sa.Column("elapsed_ms", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("tokens_per_second", sa.Float()),
        sa.Column("estimated_chapter_time_s", sa.Float()),
        sa.Column("estimated_chapter_chars", sa.Integer(), nullable=False, server_default="3000"),
        sa.Column("quality_score", sa.Float()),
        sa.Column("quality_detail", postgresql.JSONB()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # ─── 层级快照(世界结构版本) ────────────────────────────
    op.create_table(
        "analyzer_hierarchy_snapshots",
        sa.Column(
            "novel_id",
            sa.Text(),
            sa.ForeignKey("analyzer_novels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("tag", sa.Text(), nullable=False, server_default=""),
        sa.Column("snapshot_json", postgresql.JSONB(), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(), nullable=False, server_default=_JSONB_EMPTY_OBJ),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    for table in (
        "analyzer_hierarchy_snapshots",
        "analyzer_benchmark_records",
        "analyzer_usage_events",
        "analyzer_app_settings",
        "analyzer_entity_dictionary",
        "analyzer_entity_overrides",
        "analyzer_world_structure_overrides",
        "analyzer_layer_layouts",
        "analyzer_world_structures",
        "analyzer_map_user_overrides",
        "analyzer_map_layouts",
        "analyzer_analysis_tasks",
        "analyzer_bookmarks",
        "analyzer_user_state",
        "analyzer_messages",
        "analyzer_conversations",
        "analyzer_chapter_facts",
        "analyzer_chapters",
        "analyzer_novels",
    ):
        op.drop_table(table)
