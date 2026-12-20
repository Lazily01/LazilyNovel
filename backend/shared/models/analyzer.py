"""作品分析引擎（analyzer）的表模型。

引擎与主应用共享 Postgres：analyzer_* 表由 Alembic 迁移管理
（a9e8f7c6b5d4 + a7f3e9d2c1b5），本文件是它们的 ORM 映射。注册进
Base.metadata 后，迁移冒烟测试把引擎表也纳入「迁移与模型零漂移」保障
（此前 analyzer_* 是排除清单）。

引擎侧走 async SQLAlchemy 会话（src/db/database.py 的 async_session），
主应用侧不直接读写这些表（跨域访问统一走 src.db.* store / bridge）。
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector

from shared.database import Base

# JSONB 的 sqlite 变体：SQLite 测试建表（create_all）没有 JSONB/vector 类型，
# 变体让模型在两种方言下都能编译；PG 端仍是 JSONB（与迁移产物一致）。
JSONB_V = JSONB().with_variant(JSON(), "sqlite")


class AnalyzerNovel(Base):
    """小说镜像行（story_id 关联主应用 stories，legacy 导入为 NULL）。"""

    __tablename__ = "analyzer_novels"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    story_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stories.id", ondelete="CASCADE"), nullable=True, unique=True
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str | None] = mapped_column(Text)
    file_hash: Mapped[str | None] = mapped_column(Text)
    total_chapters: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    total_words: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    prescan_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    synopsis: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerChapter(Base):
    """章节（分析状态 + legacy 正文；正文唯一来源仍是主应用 chapters 表）。"""

    __tablename__ = "analyzer_chapters"
    __table_args__ = (
        UniqueConstraint("novel_id", "chapter_num", name="uq_analyzer_chapters_novel_num"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False
    )
    chapter_num: Mapped[int] = mapped_column(Integer, nullable=False)
    volume_num: Mapped[int | None] = mapped_column(Integer)
    volume_title: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    analysis_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    analyzed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    is_excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    analysis_error: Mapped[str | None] = mapped_column(Text)
    error_type: Mapped[str | None] = mapped_column(Text)


class AnalyzerChapterFact(Base):
    """章节提取产物（fact_json = ChapterFact 全量）。"""

    __tablename__ = "analyzer_chapter_facts"
    __table_args__ = (
        UniqueConstraint("novel_id", "chapter_id", name="uq_analyzer_facts_novel_chapter"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False
    )
    chapter_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("analyzer_chapters.id", ondelete="CASCADE"), nullable=False
    )
    fact_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)
    llm_model: Mapped[str | None] = mapped_column(Text)
    extracted_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    extraction_ms: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    cost_cny: Mapped[float | None] = mapped_column(Float)
    scenes_json: Mapped[dict | None] = mapped_column(JSONB_V)
    is_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    extraction_trace: Mapped[dict | None] = mapped_column(JSONB_V)


class AnalyzerChapterFactRevision(Base):
    """Paid fact backups and recoverable candidates; manuscript text stays separate."""
    __tablename__ = "analyzer_chapter_fact_revisions"
    __table_args__ = (
        UniqueConstraint("novel_id", "chapter_id", "kind", "fingerprint", name="uq_analyzer_fact_revision_snapshot"),
        Index("ix_analyzer_fact_revisions_chapter", "novel_id", "chapter_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    novel_id: Mapped[str] = mapped_column(Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False)
    chapter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("analyzer_chapters.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="backup")
    source_digest: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)
    origin_task_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerConversation(Base):
    """引擎自有问答对话。"""

    __tablename__ = "analyzer_conversations"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerMessage(Base):
    __tablename__ = "analyzer_messages"
    __table_args__ = (
        Index("ix_analyzer_messages_conv_created", "conversation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources_json: Mapped[dict | None] = mapped_column(JSONB_V)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerUserState(Base):
    """用户阅读状态（按小说一行）。"""

    __tablename__ = "analyzer_user_state"

    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), primary_key=True
    )
    last_chapter: Mapped[int | None] = mapped_column(Integer)
    scroll_position: Mapped[float | None] = mapped_column(Float)
    chapter_range: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerBookmark(Base):
    __tablename__ = "analyzer_bookmarks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False
    )
    chapter_num: Mapped[int] = mapped_column(Integer, nullable=False)
    scroll_position: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0"))
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerAnalysisTask(Base):
    """分析任务状态机。"""

    __tablename__ = "analyzer_analysis_tasks"
    __table_args__ = (
        Index("ix_analyzer_analysis_tasks_novel_status", "novel_id", "status"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    chapter_start: Mapped[int] = mapped_column(Integer, nullable=False)
    chapter_end: Mapped[int] = mapped_column(Integer, nullable=False)
    current_chapter: Mapped[int | None] = mapped_column(Integer)
    timing_summary: Mapped[dict | None] = mapped_column(JSONB_V)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerMapLayout(Base):
    """地图布局（novel_id + chapter_hash 主键）。"""

    __tablename__ = "analyzer_map_layouts"

    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), primary_key=True
    )
    chapter_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    layout_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)
    layout_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default="hierarchy")
    terrain_path: Mapped[str | None] = mapped_column(Text)
    satisfaction_json: Mapped[dict | None] = mapped_column(JSONB_V)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerMapUserOverride(Base):
    """用户拖动覆写。"""

    __tablename__ = "analyzer_map_user_overrides"

    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), primary_key=True
    )
    location_name: Mapped[str] = mapped_column(Text, primary_key=True)
    x: Mapped[float] = mapped_column(Float, nullable=False)
    y: Mapped[float] = mapped_column(Float, nullable=False)
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    constraint_type: Mapped[str] = mapped_column(Text, nullable=False, server_default="position")
    locked_parent: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerWorldStructure(Base):
    __tablename__ = "analyzer_world_structures"

    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), primary_key=True
    )
    structure_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)
    # 空默认由迁移管理（'[]'::jsonb）：模型不声明，避免 SQLite create_all 语法错
    source_chapters: Mapped[list] = mapped_column(JSONB_V, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerLayerLayout(Base):
    __tablename__ = "analyzer_layer_layouts"

    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), primary_key=True
    )
    layer_id: Mapped[str] = mapped_column(Text, primary_key=True)
    chapter_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    layout_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)
    layout_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default="hierarchy")
    terrain_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerEntityOverride(Base):
    __tablename__ = "analyzer_entity_overrides"
    __table_args__ = (
        UniqueConstraint(
            "novel_id", "override_type", "override_key",
            name="uq_analyzer_entity_overrides_novel_type_key",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False
    )
    override_type: Mapped[str] = mapped_column(Text, nullable=False)
    override_key: Mapped[str] = mapped_column(Text, nullable=False)
    override_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerEntityDictionary(Base):
    __tablename__ = "analyzer_entity_dictionary"
    __table_args__ = (
        UniqueConstraint("novel_id", "name", name="uq_analyzer_entity_dict_novel_name"),
        Index("ix_analyzer_entity_dict_novel_type", "novel_id", "entity_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str | None] = mapped_column(Text)
    frequency: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    confidence: Mapped[str] = mapped_column(Text, nullable=False, server_default="medium")
    # 空默认由迁移管理（'[]'::jsonb）
    aliases: Mapped[list] = mapped_column(JSONB_V, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    sample_context: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerAppSetting(Base):
    __tablename__ = "analyzer_app_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerUsageEvent(Base):
    __tablename__ = "analyzer_usage_events"
    __table_args__ = (
        Index("ix_analyzer_usage_events_type", "event_type"),
        Index("ix_analyzer_usage_events_time", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    # 列名 "metadata" 是 Declarative 保留属性名，ORM 属性用 metadata_json
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONB_V, nullable=False)  # 空默认由迁移管理（'{}'::jsonb）)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerBenchmarkRecord(Base):
    __tablename__ = "analyzer_benchmark_records"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    context_window: Mapped[int | None] = mapped_column(Integer)
    elapsed_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    tokens_per_second: Mapped[float | None] = mapped_column(Float)
    estimated_chapter_time_s: Mapped[float | None] = mapped_column(Float)
    estimated_chapter_chars: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3000"))
    quality_score: Mapped[float | None] = mapped_column(Float)
    quality_detail: Mapped[dict | None] = mapped_column(JSONB_V)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerHierarchySnapshot(Base):
    __tablename__ = "analyzer_hierarchy_snapshots"

    novel_id: Mapped[str] = mapped_column(
        Text, ForeignKey("analyzer_novels.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    tag: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    snapshot_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB_V, nullable=False)  # 空默认由迁移管理（'{}'::jsonb）)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalyzerChapterEmbedding(Base):
    """章节文本 + 事实摘要向量（语义检索）。"""

    __tablename__ = "analyzer_chapter_embeddings"
    __table_args__ = (
        Index(
            "ix_chapter_emb_cosine",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    novel_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    chapter_num: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc: Mapped[str] = mapped_column(Text, nullable=False)
    source_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_space_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024).with_variant(JSON(), "sqlite"))
    updated_at: Mapped[object] = mapped_column(DateTime, nullable=False, server_default=func.now())


class AnalyzerEntityEmbedding(Base):
    """实体描述向量（角色/地点/概念/组织）。"""

    __tablename__ = "analyzer_entity_embeddings"
    __table_args__ = (
        Index(
            "ix_entity_emb_cosine",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    novel_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    eid: Mapped[str] = mapped_column(String(120), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    first_chapter: Mapped[int | None] = mapped_column(Integer)
    # doc 为最近一次章节事实的描述，first_chapter 不是该描述的版本来源。
    source_chapter: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_space_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    doc: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024).with_variant(JSON(), "sqlite"))
    updated_at: Mapped[object] = mapped_column(DateTime, nullable=False, server_default=func.now())
