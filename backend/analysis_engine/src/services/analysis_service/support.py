"""Module-level helpers for the analysis service."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from src.infra.llm_client import LLMError, LLMParseError, LLMTimeoutError
from src.services.embedding_service import EmbeddingDimensionError

logger = logging.getLogger(__name__)

def _active_endpoint() -> dict | None:
    """当前实际使用的 LLM 端点（主应用激活文本端点）。"""
    from src.db import main_app_bridge

    return main_app_bridge.fetch_active_text_endpoint_sync()


def _current_model_name() -> str:
    ep = _active_endpoint()
    return ep["model"] if ep else ""


async def _chapter_content_matches(novel_id: str, chapter_num: int, expected: str) -> bool:
    """Only persist facts extracted from the chapter's current text."""
    from src.db import chapter_store

    current = await chapter_store.get_chapter_content(novel_id, chapter_num)
    return bool(
        current
        and not current.get("is_excluded")
        and current.get("content") == expected
    )


# Front/back matter keywords — generic title-based detection. Chapters titled
# 自序/再版自序/韩文版自序/后记/跋 etc. are not narrative content and are
# skipped during analysis (unless the user explicitly included them).
_FRONT_MATTER_KEYWORDS = (
    "自序", "序言", "代序", "译者序", "作者序", "编者序",
    "前言", "引言", "出版说明", "写在前面",
)
_BACK_MATTER_KEYWORDS = (
    "后记", "跋", "致谢", "附录", "完本感言", "完结感言", "上架感言",
)


def _is_front_back_matter(title: str | None) -> bool:
    if not title:
        return False
    t = title.strip()
    if any(kw in t for kw in _FRONT_MATTER_KEYWORDS):
        return True
    if any(kw in t for kw in _BACK_MATTER_KEYWORDS):
        return True
    return False


def _is_cloud_endpoint() -> bool:
    ep = _active_endpoint()
    return bool(ep) and "11434" not in (ep.get("base_url") or "")

# Keywords that indicate a content-policy rejection from cloud APIs
_CONTENT_POLICY_SIGNALS = [
    "content_filter", "content_policy", "sensitive_words", "sensitive",
    "violated", "blocked", "safety", "moderation", "inappropriate",
    "涉黄", "涉暴", "违规", "审核",
]


def _classify_error(exc: Exception) -> tuple[str, str]:
    """Return (error_type, error_message) for a failed chapter exception.

    error_type values: timeout | content_policy | http_error | parse_error
                       | embedding_dimension | unknown
    """
    msg = str(exc)
    if isinstance(exc, LLMTimeoutError):
        return "timeout", msg[:500]
    if isinstance(exc, LLMParseError):
        return "parse_error", msg[:500]
    if isinstance(exc, LLMError):
        lower = msg.lower()
        if any(kw in lower for kw in _CONTENT_POLICY_SIGNALS):
            return "content_policy", msg[:500]
        return "http_error", msg[:500]
    # pgvector 维度不匹配：配置级错误，重试无意义（见 pipeline 重试跳过逻辑）
    if isinstance(exc, EmbeddingDimensionError):
        return "embedding_dimension", msg[:500]
    return "unknown", msg[:500]

