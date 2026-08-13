"""伏笔状态转移日志 —— 独立持久化，非 LLM 重抽。"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ForeshadowingTransition(Base):
    """每条记录对应一次伏笔状态的明确转移。"""

    __tablename__ = "foreshadowing_transitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    foreshadowing_uuid: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True, comment="Neo4j 中 Foreshadowing 实体的 UUID"
    )
    summary: Mapped[str] = mapped_column(
        Text, nullable=False, default="", comment="伏笔内容摘要（状态转移时的快照）"
    )
    old_status: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="pending/paid_off/dropped/none（none=首次记录）"
    )
    new_status: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="pending/paid_off/dropped"
    )
    triggered_by: Mapped[str] = mapped_column(
        String(20), nullable=False, default="llm_extraction", comment="llm_extraction|manual"
    )
    chapter_number: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="触发本次状态转移的章节序号（nullable=全量构建时可能无法对应）"
    )
    transition_reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", comment="转移理由/LLM 给出的判断依据"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()  # L6：与其他表一致用 DB 本地时间，原 Python 侧 UTC 会早 8 小时
    )
