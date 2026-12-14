"""Async client for OpenAI-compatible APIs (Kimi, DeepSeek, Qwen Cloud, etc.)."""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

import httpx

from src.infra.llm_client import LLMError, LLMTimeoutError, LLMOutputTruncatedError, LlmUsage, _extract_json, _record_analysis_usage

logger = logging.getLogger(__name__)


# Cloud APIs can handle parallel requests — allow up to 4 concurrent calls by default.
import os as _os

_CLOUD_MAX_CONCURRENT = max(1, int(_os.environ.get("LLM_CLOUD_CONCURRENCY", "5") or 5))
_cloud_semaphore: asyncio.Semaphore | None = None
_cloud_semaphore_loop: asyncio.AbstractEventLoop | None = None


def _get_cloud_semaphore() -> asyncio.Semaphore:
    """Lazily create the semaphore in the **current** event loop.

    A module-global semaphore binds to the loop where it was first awaited. In
    dev reload / test loops a new loop would then wait forever on the old
    loop's waiters (observed as extraction stuck at chapter 1, no network).
    Recreate it when the running loop changes.
    """
    global _cloud_semaphore, _cloud_semaphore_loop
    loop = asyncio.get_running_loop()
    if _cloud_semaphore is None or _cloud_semaphore_loop is not loop:
        _cloud_semaphore = asyncio.Semaphore(_CLOUD_MAX_CONCURRENT)
        _cloud_semaphore_loop = loop
    return _cloud_semaphore


class OpenAICompatibleClient:
    """Async client for OpenAI-compatible APIs."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        max_output_tokens: int | None = None,
        capabilities: dict | None = None,
        thinking_budget: int | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        # 端点探测出的能力数据（llm_endpoints.capabilities），未探测按 base_url 猜测
        self.capabilities = capabilities
        self.thinking_budget = thinking_budget
        self._thinking_rejected = False
        self._reasoning_reserve_tokens = 0
        # 输出上限钳制（OpenAI 兼容端点大多宽容，但严格
        # 实现（vLLM/部分网关）对超限 max_tokens 同样 400）
        from shared.constants import DEFAULT_MAX_OUTPUT_TOKENS_CAP
        self.max_output_tokens = max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS_CAP

    def _quirk(self, key: str):
        """读服务商 quirk：capabilities 数据优先，回退 base_url 猜测（shared/llm/quirks）。"""
        from shared.llm.quirks import resolve_quirk

        if key == "disable_thinking" and self._thinking_rejected:
            return False
        return resolve_quirk(self.capabilities, self.base_url, key)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _make_client(self, timeout: float | httpx.Timeout) -> httpx.AsyncClient:
        """Create httpx client honoring system proxy env vars.

        trust_env=True is required for users in geo-restricted regions who
        reach OpenAI-compatible services via Clash/V2Ray. If proxy is down, requests
        fail with a clear ConnectError (preferable to silent 403 geo-block).
        """
        return httpx.AsyncClient(trust_env=True, timeout=timeout)

    def _is_local_server(self) -> bool:
        return any(host in self.base_url for host in ("localhost", "127.0.0.1", "0.0.0.0"))

    async def generate(
        self,
        system: str,
        prompt: str,
        format: dict | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: int = 120,
        num_ctx: int | None = None,  # ignored, Ollama-only
        _reasoning_retry: bool = True,
    ) -> tuple[str | dict, LlmUsage]:
        """Call OpenAI-compatible chat completions API.

        Returns (content, usage) tuple. Content is dict when format is given, str otherwise.
        """
        # 本地 OpenAI 兼容服务（LM Studio/vLLM/Ollama-openai）推理慢，至少给 600s
        if self._is_local_server():
            timeout = max(timeout, 600)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        # Cap max_tokens to provider limit（capabilities 数据优先，回退服务商猜测）
        thinking_room = self.thinking_budget if self.thinking_budget and self.thinking_budget > 0 else 0
        effective_max = max_tokens + thinking_room + self._reasoning_reserve_tokens
        provider_cap = self._quirk("max_output_tokens")
        if provider_cap:
            effective_max = min(effective_max, int(provider_cap))
        effective_max = min(effective_max, self.max_output_tokens)
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": effective_max,
            "stream": False,
        }
        if format is not None:
            # Some providers (Zhipu GLM, Yi) don't fully support response_format
            # and may hang or error. Only use it for known-compatible providers.
            if self._quirk("json_response_format"):
                payload["response_format"] = {"type": "json_object"}

        # 火山方舟 doubao seed 系列默认深度思考，先想后答极慢。关闭 thinking 提速
        if self._quirk("disable_thinking") and not thinking_room:
            payload["thinking"] = {"type": "disabled"}

        started_at = time.monotonic()
        sem = _get_cloud_semaphore()
        async with sem:
            logger.debug("Cloud semaphore acquired for generate()")
            try:
                async with self._make_client(
                    httpx.Timeout(timeout, connect=10.0)
                ) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        json=payload,
                        headers=self._headers(),
                    )
                    # OpenAI 兼容中转站可接多家模型，不能把主机能力当成模型能力。
                    # 仅对明确拒绝 thinking:disabled 的 400 移除此可选参数重试一次。
                    error_text = resp.text.lower() if resp.status_code == 400 else ""
                    if "thinking" in payload and "thinking" in error_text and "disabled" in error_text and "not supported" in error_text:
                        _record_analysis_usage("openai", self.model, LlmUsage(), started_at, success=False,
                                               error="Provider rejected optional thinking parameter")
                        self._thinking_rejected = True
                        payload.pop("thinking")
                        resp = await client.post(
                            f"{self.base_url}/chat/completions", json=payload, headers=self._headers(),
                        )
                    resp.raise_for_status()
            except httpx.TimeoutException as exc:
                _record_analysis_usage("openai", self.model, LlmUsage(), started_at, success=False, error=type(exc).__name__)
                raise LLMTimeoutError(
                    f"Cloud API request timed out after {timeout}s"
                ) from exc
            except httpx.HTTPStatusError as exc:
                _record_analysis_usage("openai", self.model, LlmUsage(), started_at, success=False,
                                       error=f"HTTP {exc.response.status_code}")
                raise LLMError(
                    f"Cloud API HTTP error {exc.response.status_code}: "
                    f"{exc.response.text[:300]}"
                ) from exc
            except httpx.RequestError as exc:
                _record_analysis_usage("openai", self.model, LlmUsage(), started_at, success=False, error=type(exc).__name__)
                raise

        usage = LlmUsage()
        try:
            data = resp.json()
            usage_data = data.get("usage") or {}
            usage = LlmUsage(
                prompt_tokens=usage_data.get("prompt_tokens", 0),
                completion_tokens=usage_data.get("completion_tokens", 0),
                total_tokens=usage_data.get("total_tokens", 0),
            )
            choices = data.get("choices") or []
            if not choices:
                raise LLMError("Empty choices in cloud API response")
            choice = choices[0]
            message = choice.get("message") or {}
            content = message.get("content") or ""
            from src.extraction.diagnostics import record
            record("transport.content", content, model=self.model,
                   finish_reason=choice.get("finish_reason", ""))
            finish_reason = choice.get("finish_reason", "")
            if finish_reason == "length":
                # Some relay models cannot disable reasoning. Repeating the
                # same total budget starves visible JSON on every retry. Only
                # reserve extra room after observed reasoning consumed it;
                # keep the caller's bounded retry and the endpoint output cap.
                details = usage_data.get("completion_tokens_details") or {}
                reasoning = details.get("reasoning_tokens", 0)
                if not reasoning and not content and message.get("reasoning_content"):
                    reasoning = usage.completion_tokens
                if isinstance(reasoning, int) and reasoning > 0:
                    self._reasoning_reserve_tokens = max(self._reasoning_reserve_tokens, reasoning)
            if not content:
                if finish_reason == "length":
                    raise LLMOutputTruncatedError("Output budget exhausted before visible content")
                raise LLMError("Empty content in cloud API response")
            if format is not None:
                if finish_reason == "length":
                    raise LLMOutputTruncatedError(
                        "Structured output reached max_tokens; incomplete facts rejected"
                    )

                # Strip <think> blocks that some models emit despite not being requested
                from src.infra.llm_client import _strip_thinking
                content = _strip_thinking(content).strip()

                try:
                    result = json.loads(content)
                except json.JSONDecodeError:
                    result = _extract_json(content, allow_repair=False)
            else:
                result = content
        except Exception as exc:
            # The application ledger already records this call. Expose the
            # provider's returned usage to the bounded caller retry too, so a
            # failed structured response is not omitted from extraction totals.
            exc.usage = usage
            _record_analysis_usage("openai", self.model, usage, started_at, success=False, error=str(exc))
            next_max = min(max_tokens + thinking_room + self._reasoning_reserve_tokens, self.max_output_tokens)
            if provider_cap:
                next_max = min(next_max, int(provider_cap))
            if (isinstance(exc, LLMOutputTruncatedError) and _reasoning_retry
                    and self._reasoning_reserve_tokens > 0 and next_max > effective_max):
                try:
                    result, retry_usage = await self.generate(system, prompt, format=format,
                        temperature=temperature, max_tokens=max_tokens, timeout=timeout, _reasoning_retry=False)
                except Exception as retry_error:
                    paid_retry = getattr(retry_error, "usage", None) or LlmUsage()
                    retry_error.usage = LlmUsage(usage.prompt_tokens + paid_retry.prompt_tokens,
                        usage.completion_tokens + paid_retry.completion_tokens, usage.total_tokens + paid_retry.total_tokens)
                    raise
                return result, LlmUsage(usage.prompt_tokens + retry_usage.prompt_tokens,
                    usage.completion_tokens + retry_usage.completion_tokens, usage.total_tokens + retry_usage.total_tokens)
            raise
        _record_analysis_usage("openai", self.model, usage, started_at)
        return result, usage

    async def generate_stream(
        self,
        system: str,
        prompt: str,
        timeout: int = 180,
    ) -> AsyncIterator[str]:
        """Stream tokens from OpenAI-compatible chat completions API.

        Uses SSE format: `data: {...}` lines, terminated by `data: [DONE]`.
        Does NOT acquire the semaphore (same rationale as OllamaClient).
        """
        if self._is_local_server():
            timeout = max(timeout, 600)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        # 火山方舟 doubao 深度思考关闭（与 generate 一致）
        if self._quirk("disable_thinking") and not (self.thinking_budget and self.thinking_budget > 0):
            payload["thinking"] = {"type": "disabled"}

        logger.debug("generate_stream() sending request to cloud API (no semaphore)")
        started_at = time.monotonic()
        usage = LlmUsage()
        completed = False
        try:
            async with self._make_client(
                httpx.Timeout(timeout, connect=10.0)
            ) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=self._headers(),
                ) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        # SSE format: "data: {json}" or "data: [DONE]"
                        if line.startswith("data: "):
                            line = line[6:]
                        if line.strip() == "[DONE]":
                            completed = True
                            break
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if chunk.get("usage"):
                            data = chunk["usage"]
                            usage = LlmUsage(
                                prompt_tokens=data.get("prompt_tokens", 0),
                                completion_tokens=data.get("completion_tokens", 0),
                                total_tokens=data.get("total_tokens", 0),
                            )
                        choices = chunk.get("choices") or []
                        delta = choices[0].get("delta", {}) if choices else {}
                        token = delta.get("content", "")
                        if token:
                            yield token
                    else:
                        completed = True
        finally:
            _record_analysis_usage(
                "openai", self.model, usage, started_at,
                success=completed, error=None if completed else "Stream interrupted",
            )
