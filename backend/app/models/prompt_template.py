"""提示词模板（风格层）：官方预设 + 用户自定义，增量注入写作引擎。

产品定位（对齐白梦写作的「选择提示词模版」）：
- official：内置风格预设（去AI味/女频古言等），随代码发布，不可删除；
- custom：用户自建，私有，可增删改。
模板只作为「风格层」注入引擎（叠加在硬约束与记忆层之上），
不替换视角锁定/出场纪律/节拍卡等硬约束，防模板间互相打架或绕过质量门。
"""
from __future__ import annotations

import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint, func, Index
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

# 模板种类
KIND_OFFICIAL = "official"
KIND_CUSTOM = "custom"


class PromptTemplate(Base):
    """一条可注入写作引擎的风格层提示词模板。

    official：内置风格预设，随代码发布，不可修改不可删除；
    custom：用户自建；is_public=True 时进入「公开模板」社区（他人可收藏使用，不可修改）。
    """

    __tablename__ = "prompt_templates"
    __table_args__ = (
        # 索引名与迁移 d7c9e1f2a3b4 保持一致（不走 ix_<table>_<col> 自动命名）
        Index("ix_prompt_templates_creator", "creator_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[str | None] = mapped_column(String(200), nullable=True, default="")
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default=KIND_CUSTOM
    )  # official | custom
    creator_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )  # 官方模板为 NULL
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    usage_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PromptTemplateFavorite(Base):
    """模板收藏：用户 ↔ 模板 多对多。"""

    __tablename__ = "prompt_template_favorites"
    __table_args__ = (
        UniqueConstraint("user_id", "template_id", name="uq_template_fav_user_tpl"),
        # 索引名与迁移 e2f3a4b5c6d7 保持一致（不走 ix_<table>_<col> 自动命名）
        Index("ix_prompt_template_favorites_user", "user_id"),
        Index("ix_prompt_template_favorites_template", "template_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    template_id: Mapped[int] = mapped_column(
        ForeignKey("prompt_templates.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )


Index("ix_prompt_templates_kind_usage", PromptTemplate.kind, PromptTemplate.usage_count.desc())
Index("ix_prompt_templates_public_usage", PromptTemplate.is_public, PromptTemplate.usage_count.desc())
