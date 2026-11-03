"""作品规划材料文档（故事级）：角色 DNA、节拍、确认表与连续性账本。"""
from __future__ import annotations

import datetime

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CraftDoc(Base):
    """创作材料（故事级）：每种材料一个故事一份（upsert by story_id + kind）。

    kind：
    - `confirmation` 规划确认表（零 LLM 拼装，建书时落库）
    - `dna` 角色DNA档案（Markdown，LLM 生成）
    - `beats` 情绪节拍表（Markdown，LLM 生成；卷末滚动会补下一卷）
    - `progress` 创作进度账本（Markdown，**追加式**、上限 8000 字；由对话里的
      `tool_progress` 手记，**不是**系统自动维护）

    内容一律是 Markdown —— 给人读、也直接注入写作 prompt 当材料。

    ## 边界（2026-09-17 明确；起因是"写书链路太乱"的审计）

    **本表只管「创作方法论材料」，不参与章节级规划。** 章节级规划（篇/卷/章、
    每章要讲什么、伏笔埋设与回收章、人物状态、禁止提前、创作纪律）一律在
    `analysis_results(analysis_type="story_blueprint")` —— 那是规划的**唯一事实源**；
    大纲树 `Story.plots` 是它的一个视图，双向同步见 `blueprint_service/_sync.py`。

    两处容易混、都**同名不同物**：

    - `beats`（本表 Markdown）↔ 蓝图契约的 `beats`（结构化 segments）：
      蓝图那个字段历史上一从没被填过。读取蓝图时由
      `blueprint_service._sync.beats_from_markdown` 把本表的 Markdown **投影**进去
      —— 源仍是本表，不反向写（见 `_store.get_story_blueprint`）。
    - `progress`（本表 = Markdown 连续性账本）↔ 蓝图 `progress`（结构化状态）：
      **两件不同的事，不要合并**。前者是"长篇不崩的地基"（人物状态/能力/伏笔账本/
      续写入口，AI 在对话里手记）；后者是系统自动维护的"写到哪了"
      （已写章数/当前卷/下一章方向/禁止提前），由 `_roll` 在每个卷末更新。
    """

    __tablename__ = "craft_docs"
    __table_args__ = (
        UniqueConstraint("story_id", "kind", name="uq_craft_docs_story_kind"),
        # 索引名与迁移 c8a1b2c3d4e5 保持一致（不走 ix_<table>_<col> 自动命名）
        Index("ix_craft_docs_story", "story_id"),
        Index("ix_craft_docs_user_story_updated", "user_id", "story_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    story_id: Mapped[int] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="创作材料")
    content: Mapped[str | None] = mapped_column(Text, nullable=True, default="")

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
