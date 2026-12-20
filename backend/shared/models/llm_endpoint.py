"""LLM 端点配置表：用户的多个 LLM 服务端点（文本/图像/Embedding）。

设计：
- 一行 = 一个端点（kind=text/image/embedding）
- protocol 固定为 openai（/chat/completions 兼容）
- 每个用户每个 kind 同时只能有一个 is_active=true（业务层保证，DB 不加部分唯一索引以兼容 SQLite）
- 端点之间互不干扰，用户随时切换激活
"""
from __future__ import annotations

import datetime
import enum

from sqlalchemy import JSON, Boolean, Enum, ForeignKey, Index, Integer, LargeBinary, String, func
from shared.datetime_type import UTCDateTime as DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared.database import Base


class LLMEndpointKind(str, enum.Enum):
    text = "text"
    image = "image"
    embedding = "embedding"


class LLMService(Base):
    """一份服务连接；同类型模型共享地址与密钥。"""
    __tablename__ = "llm_services"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(20))
    base_url: Mapped[str] = mapped_column(String(255))
    api_key_enc: Mapped[bytes] = mapped_column(LargeBinary)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class LLMEndpoint(Base):
    """用户配置的一个 LLM 服务端点。"""

    __tablename__ = "llm_endpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    kind: Mapped[LLMEndpointKind] = mapped_column(
        Enum(LLMEndpointKind, name="llm_endpoint_kind"), nullable=False, index=True
    )

    name: Mapped[str] = mapped_column(String(60), nullable=False)
    legacy_base_url: Mapped[str] = mapped_column("base_url", String(255), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    legacy_api_key_enc: Mapped[bytes] = mapped_column("api_key_enc", LargeBinary, nullable=False, default=b"")

    service_id: Mapped[int | None] = mapped_column(ForeignKey("llm_services.id", ondelete="RESTRICT"), nullable=True, index=True)
    service: Mapped[LLMService | None] = relationship(lazy="joined")

    @property
    def base_url(self) -> str:
        return self.service.base_url if self.service else self.legacy_base_url

    @base_url.setter
    def base_url(self, value: str) -> None:
        if self.service:
            self.service.base_url = value
        else:
            self.legacy_base_url = value

    @property
    def api_key_enc(self) -> bytes:
        return self.service.api_key_enc if self.service else self.legacy_api_key_enc

    @api_key_enc.setter
    def api_key_enc(self, value: bytes) -> None:
        if self.service:
            self.service.api_key_enc = value
        else:
            self.legacy_api_key_enc = value

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    protocol: Mapped[str] = mapped_column(
        String(20), nullable=False, default="openai", server_default="openai"
    )

    # 文本端点专属：结构化提取模式
    # json_schema → 用 response_format json_schema（质量最高，需模型支持）
    # json_object → 用 response_format json_object（兼容性好，所有模型支持）
    extraction_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="json_schema", server_default="json_schema"
    )

    # 文本端点专属：该模型单次请求允许的最大输出 tokens（输出+思考共享）。
    # None = 未配置，走代码里的全局兜底上限（严格网关超限会被 400 拒绝）。
    max_output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # 端点探测出的模型能力（json_schema_supported / reranker_supported /
    # disable_thinking ...）。NULL = 未探测，消费方回退到按 base_url 猜测
    # （shared/llm/quirks.py）。方向：模型事实存数据，不写死在 if 分支里。
    capabilities: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )


# 复合索引：按 user + kind 查激活端点是热路径
Index("ix_llm_endpoints_user_kind", LLMEndpoint.user_id, LLMEndpoint.kind)
Index("ix_llm_endpoints_user_kind_sort", LLMEndpoint.user_id, LLMEndpoint.kind, LLMEndpoint.sort_order)
