"""shared.llm：主应用与分析引擎共用的 LLM 协议层与错误分类学。"""
from shared.llm.anthropic_protocol import (  # noqa: F401
    ANTHROPIC_VERSION,
    DEFAULT_MAX_TOKENS,
    headers as anthropic_headers,
    messages_url as anthropic_messages_url,
    openai_payload_to_anthropic,
)
from shared.llm.errors import (  # noqa: F401
    LLMAuthError,
    LLMContentBlocked,
    LLMInvalidParams,
    LLMQuotaError,
    LLMRateLimited,
    LLMServerError,
    LLMUpstreamFailure,
    classify_upstream_failure,
    is_thinking_param_rejection,
)
