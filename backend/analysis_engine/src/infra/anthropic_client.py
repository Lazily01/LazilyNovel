"""Async client for Anthropic Claude API.

Anthropic uses a different protocol from OpenAI:
  - Auth:     x-api-key + anthropic-version headers (not Bearer)
  - Endpoint: POST /v1/messages (not /chat/completions)
  - System:   top-level "system" field (not a message role)
  - Response: content[0].text (not choices[0].message.content)
  - Tokens:   usage.input_tokens / output_tokens (not prompt/completion)
  - Stream:   typed SSE events (content_block_delta, message_stop)

Interface is intentionally identical to OpenAICompatibleClient so the
factory in llm_client.py can swap it in transparently.
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
from collections.abc import AsyncIterator

import httpx

from src.infra.llm_client import LLMError, LLMTimeoutError, LlmUsage, _extract_json, _record_analysis_usage
from src.infra.openai_client import _repair_truncated_json

logger = logging.getLogger(__name__)

# Anthropic API version header (required by the API)
_ANTHROPIC_VERSION = "2023-06-01"
# Some Anthropic-compatible reasoning models do not honor budget_tokens as a
# hard ceiling.  If they consume the whole response budget before emitting a
# text block, retry once with enough headroom for a long reasoning trace.
_THINKING_RETRY_HEADROOM = 12288

# 与主应用共用同一「单次最大输出 tokens」兜底上限（严格网关超限直接 400）；
# 端点级 max_output_tokens（llm_endpoints 表）优先。
from shared.constants import DEFAULT_MAX_OUTPUT_TOKENS_CAP  # noqa: E402

# Reuse the cloud semaphore from openai_client (3 concurrent cloud calls)
from src.infra.openai_client import _get_cloud_semaphore  # noqa: E402


class AnthropicClient:
    """Async client for Anthropic Claude API."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        thinking_budget: int = 2048,
        max_output_tokens: int | None = None,
        capabilities: dict | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.thinking_budget = max(0, thinking_budget)
        self.max_output_tokens = max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS_CAP
        self.capabilities = capabilities

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": _ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def _quirk(self, key: str):
        """读服务商 quirk：capabilities 数据优先，回退 base_url 猜测（shared/llm/quirks）。"""
        from shared.llm.quirks import resolve_quirk

        return resolve_quirk(self.capabilities, self.base_url, key)

    def _make_client(self, timeout: float | httpx.Timeout) -> httpx.AsyncClient:
        """Create httpx client honoring env proxy (required for geo-restricted regions)."""
        return httpx.AsyncClient(trust_env=True, timeout=timeout)

    async def generate(
        self,
        system: str,
        prompt: str,
        format: dict | None = None,  # noqa: A002
        temperature: float = 0.1,
        max_tokens: int = 16384,
        timeout: int = 120,
        num_ctx: int | None = None,  # ignored — Anthropic manages context internally
    ) -> tuple[str | dict, LlmUsage]:
        """Call Anthropic Messages API.

        Returns (content, usage) tuple. Content is dict when format is given, str otherwise.
        Note: Anthropic does not support a native JSON mode.  When format is given we
        rely on the model to produce valid JSON (Claude models do this reliably) and
        fall back to _extract_json for robustness.
        """
        payload: dict = {
            "model": self.model,
            # Anthropic 将 thinking 和正文共同计入 max_tokens。这里的
            # max_tokens 是各业务调用方声明的“结果输出预算”，因此总额度
            # 必须额外加上思考预算，否则短 JSON 任务会只返回 thinking block。
            # 总额不得超过端点输出上限，否则严格网关直接 400。
            "max_tokens": min(max_tokens + self.thinking_budget, self.max_output_tokens),
            "temperature": temperature,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
        }
        if self.thinking_budget > 0:
            payload["thinking"] = {
                "type": "enabled",
                "budget_tokens": self.thinking_budget,
            }
        elif self._quirk("disable_thinking"):
            # 关了思考也必须显式声明：2026-09-22 实测，火山 anthropic 兼容端点
            # 缺省开思考（不发 thinking 参数时返回块 ['thinking', 'text']），
            # 于是「预算 0」形同虚设 —— 抽取/一致性检查因此出现 300s 超时与
            # 「思考吃光输出预算、正文为空」。
            payload["thinking"] = {"type": "disabled"}

        total_prompt_tokens = 0
        total_completion_tokens = 0
        # 每次调用的耗时进日志（2026-09-22）：速度问题此前只能拼时间轴反推
        import time as _tm

        _t0 = _tm.monotonic()
        sem = _get_cloud_semaphore()
        async with sem:
            logger.debug("Anthropic semaphore acquired for generate()")
            for attempt in range(2):
                try:
                    request_timeout = timeout if attempt == 0 else max(timeout, 180)
                    async with self._make_client(
                        httpx.Timeout(request_timeout, connect=10.0)
                    ) as client:
                        resp = await client.post(
                            f"{self.base_url}/v1/messages",
                            json=payload,
                            headers=self._headers(),
                        )
                        resp.raise_for_status()
                except httpx.TimeoutException as exc:
                    raise LLMTimeoutError(
                        f"Anthropic API request timed out after {request_timeout}s"
                    ) from exc
                except httpx.HTTPStatusError as exc:
                    status = exc.response.status_code
                    body_text = exc.response.text
                    # 400 先分类：内容审核拦截/鉴权/欠费/参数非法给用户可读消息
                    from shared.llm.errors import (
                        LLMAuthError,
                        LLMContentBlocked,
                        LLMInvalidParams,
                        LLMQuotaError,
                        classify_upstream_failure,
                    )

                    classified = classify_upstream_failure(status, body_text)
                    if isinstance(
                        classified, (LLMContentBlocked, LLMAuthError, LLMQuotaError, LLMInvalidParams)
                    ):
                        raise LLMError(str(classified)) from exc
                    raise LLMError(
                        f"Anthropic API HTTP error {status}: {body_text[:300]}"
                    ) from exc

                data = resp.json()
                usage_data = data.get("usage", {})
                # 必须把 cache_read/cache_creation 一起算：命中 prompt 缓存时
                # input_tokens 只报未缓存的那部分（实测 12,608 被报成 53）。
                from shared.llm.usage import anthropic_input_tokens, anthropic_output_tokens

                total_prompt_tokens += anthropic_input_tokens(usage_data)
                total_completion_tokens += anthropic_output_tokens(usage_data)

                # thinking 模式下正文可能分散在多个 text block。
                content_blocks = data.get("content", [])
                content = "".join(
                    block.get("text", "")
                    for block in content_blocks
                    if block.get("type") == "text"
                )
                if content:
                    break

                if attempt == 0 and data.get("stop_reason") == "max_tokens":
                    next_budget = min(
                        max(
                            payload["max_tokens"] * 2,
                            max_tokens + _THINKING_RETRY_HEADROOM,
                        ),
                        self.max_output_tokens,
                    )
                    if next_budget > payload["max_tokens"]:
                        payload["max_tokens"] = next_budget
                        logger.warning(
                            "Anthropic reasoning exhausted the response budget before text; "
                            "retrying once with max_tokens=%d",
                            next_budget,
                        )
                        continue

                failed_usage = LlmUsage(
                    prompt_tokens=total_prompt_tokens,
                    completion_tokens=total_completion_tokens,
                    total_tokens=total_prompt_tokens + total_completion_tokens,
                )
                if not content_blocks:
                    _record_analysis_usage("anthropic", self.model, failed_usage, _t0, success=False, error="Empty content")
                    raise LLMError("Empty content in Anthropic API response")
                _record_analysis_usage("anthropic", self.model, failed_usage, _t0, success=False, error="Empty text")
                raise LLMError(
                    "Empty text in Anthropic API response "
                    f"(block types: {[b.get('type') for b in content_blocks]}; "
                    f"stop_reason: {data.get('stop_reason')})"
                )

        stop_reason = data.get("stop_reason", "")
        usage = LlmUsage(
            prompt_tokens=total_prompt_tokens,
            completion_tokens=total_completion_tokens,
            total_tokens=total_prompt_tokens + total_completion_tokens,
        )
        logger.info(
            "引擎LLM调用 model=%s 总=%.1fs in=%d out=%d stop=%s",
            self.model, _tm.monotonic() - _t0,
            total_prompt_tokens, total_completion_tokens, stop_reason,
        )

        try:
            if format is not None:
                if stop_reason == "max_tokens":
                    logger.warning(
                        "Anthropic output truncated (stop_reason=max_tokens), "
                        "attempting to repair JSON (%d chars)", len(content),
                    )
                    content = _repair_truncated_json(content)

                try:
                    result = json.loads(content)
                except json.JSONDecodeError:
                    result = _extract_json(content)
            else:
                result = content
        except Exception as exc:
            _record_analysis_usage("anthropic", self.model, usage, _t0, success=False, error=str(exc))
            raise
        _record_analysis_usage("anthropic", self.model, usage, _t0)
        return result, usage

    async def generate_stream(
        self,
        system: str,
        prompt: str,
        timeout: int = 180,
    ) -> AsyncIterator[str]:
        """Stream tokens from Anthropic Messages API.

        Anthropic SSE events we care about:
          event: content_block_delta
          data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"..."}}

          event: message_stop
          data: {"type":"message_stop"}

        Does NOT acquire the semaphore (same rationale as OpenAI streaming).
        """
        payload = {
            "model": self.model,
            # 按最大需求请求，发出前钳制到端点输出上限（防严格网关 400）
            "max_tokens": self.max_output_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
        }
        if self.thinking_budget > 0:
            payload["thinking"] = {
                "type": "enabled",
                "budget_tokens": self.thinking_budget,
            }
        elif self._quirk("disable_thinking"):
            # 关了思考也必须显式声明：2026-09-22 实测，火山 anthropic 兼容端点
            # 缺省开思考（不发 thinking 参数时返回块 ['thinking', 'text']），
            # 于是「预算 0」形同虚设 —— 抽取/一致性检查因此出现 300s 超时与
            # 「思考吃光输出预算、正文为空」。
            payload["thinking"] = {"type": "disabled"}

        logger.debug("Anthropic generate_stream() sending request (no semaphore)")
        import time as _tm
        from shared.llm.usage import anthropic_input_tokens, anthropic_output_tokens

        started_at = _tm.monotonic()
        usage = LlmUsage()
        completed = False
        try:
            async with self._make_client(
                httpx.Timeout(timeout, connect=10.0)
            ) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/v1/messages",
                    json=payload,
                    headers=self._headers(),
                ) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        try:
                            chunk = json.loads(line[6:].strip())
                        except json.JSONDecodeError:
                            continue

                        chunk_type = chunk.get("type", "")
                        data = chunk.get("usage") or chunk.get("message", {}).get("usage") or {}
                        if data:
                            usage.prompt_tokens = max(usage.prompt_tokens, anthropic_input_tokens(data))
                            usage.completion_tokens = max(usage.completion_tokens, anthropic_output_tokens(data))
                            usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
                        if chunk_type == "content_block_delta":
                            delta = chunk.get("delta", {})
                            if delta.get("type") == "text_delta":
                                token = delta.get("text", "")
                                if token:
                                    yield token
                        elif chunk_type == "message_stop":
                            completed = True
                            break
                        elif chunk_type == "message_delta" and chunk.get("delta", {}).get("stop_reason"):
                            completed = True
                            break
                    else:
                        completed = True
        finally:
            _record_analysis_usage(
                "anthropic", self.model, usage, started_at,
                success=completed, error=None if completed else "Stream interrupted",
            )
