"""Async LLM client backed by the main app's active text endpoint.

analyzer 不自带 LLM 配置——统一读主应用懒人写作的激活文本端点
（LLMEndpoint，Fernet 解密 api_key，见 src/db/main_app_bridge）。
按 endpoint_id 缓存：主应用切换激活端点后，下一次取自动重建 client。
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import contextvars
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.infra.openai_client import OpenAICompatibleClient

logger = logging.getLogger(__name__)

# ── 抽取埋点：按章统计 LLM 调用次数，并给每次调用打上作品/章节归属 ──
# 以前 analyzer 的调用不设 usage scope，UsageLog 里 story/chapter 全是空，
# 无法回答「抽一章到底花了几次调用」。这里用 contextvar 收集，管线按章进出。
_call_counter_ctx: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar(
    "analysis_call_counter", default=None,
)


def enter_analysis_scope(
    story_id: int | str | None, chapter_number: int, purpose: str = "extract",
) -> tuple[list[int], contextvars.Token, contextvars.Token | None]:
    """进入一章的抽取作用域：统计调用次数，并让 UsageLog 记到具体章节。"""
    counter: list[int] = [0]
    counter_token = _call_counter_ctx.set(counter)
    scope_token = None
    try:
        from app.services.usage_tracker import UsageScope, usage_scope_ctx

        try:
            numeric_story_id: int | None = int(story_id) if story_id is not None else None
        except (TypeError, ValueError):
            # 测试或独立运行可能用非数字 novel_id；仍计数，只是不归属到作品。
            numeric_story_id = None
        scope_token = usage_scope_ctx.set(UsageScope(
            story_id=numeric_story_id, chapter_number=chapter_number, purpose=purpose,
        ))
    except ImportError:  # 独立运行 analyzer 时没有主应用
        pass
    return counter, counter_token, scope_token


def exit_analysis_scope(state: tuple[list[int], contextvars.Token, contextvars.Token | None]) -> None:
    _counter, counter_token, scope_token = state
    _call_counter_ctx.reset(counter_token)
    if scope_token is not None:
        try:
            from app.services.usage_tracker import usage_scope_ctx

            usage_scope_ctx.reset(scope_token)
        except ImportError:
            pass


@dataclass
class LlmUsage:
    """Token usage from an LLM call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


def _record_analysis_usage(
    protocol: str, model: str, usage: LlmUsage, started_at: float,
    *, success: bool = True, error: str | None = None,
) -> None:
    """把分析引擎的模型费用记入主应用账本；独立运行时不依赖主应用。"""
    counter = _call_counter_ctx.get()
    if counter is not None:
        counter[0] += 1
    try:
        from app.services.usage_tracker import record_usage
    except ImportError:
        return
    record_usage(
        provider=protocol,
        model=model,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        duration_ms=int((time.monotonic() - started_at) * 1000),
        success=success,
        error=error,
    )


class LLMError(Exception):
    """Base exception for LLM client errors."""


class LLMTimeoutError(LLMError):
    """Raised when LLM request times out."""


class LLMParseError(LLMError):
    """Raised when JSON parsing of LLM response fails."""


class LLMOutputTruncatedError(LLMError):
    """Structured output reached the provider limit and cannot be trusted."""


def _strip_thinking(text: str) -> str:
    """Strip <think>...</think> blocks, including unclosed ones (truncated responses)."""
    # First strip closed <think>...</think> blocks
    result = re.sub(r"<think>[\s\S]*?</think>", "", text)
    # Then strip unclosed <think> blocks (response truncated before </think>)
    result = re.sub(r"<think>[\s\S]*$", "", result)
    return result


def _extract_json(text: str, *, allow_repair: bool = True) -> dict:
    """Try to extract JSON from text that may contain markdown fences or extra text."""
    # Strip <think>...</think> blocks (reasoning/thinking mode output from some LLMs)
    cleaned = _strip_thinking(text)
    # Strip markdown code fences
    cleaned = re.sub(r"```(?:json)?\s*", "", cleaned)
    cleaned = cleaned.strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    if not allow_repair:
        # Decode the first top-level object, never salvage an inner array from
        # an incomplete outer object (that can turn a character into a fact).
        start = re.search(r"[\{\[]", cleaned)
        if start:
            try:
                value, _ = json.JSONDecoder().raw_decode(cleaned[start.start():])
                return value
            except json.JSONDecodeError:
                pass
        raise LLMParseError("Incomplete or invalid structured JSON response")

    # Try to find JSON object {...} or array [{...}]
    for pattern in (r"\{[\s\S]*\}", r"\[[\s\S]*\]"):
        match = re.search(pattern, cleaned)
        if match:
            try:
                parsed = json.loads(match.group())
                # If LLM returned array, extract first dict element
                if isinstance(parsed, list):
                    dicts = [x for x in parsed if isinstance(x, dict)]
                    if dicts:
                        return dicts[0]
                return parsed
            except json.JSONDecodeError:
                continue

    # Try to repair truncated JSON (output hit max_tokens limit)
    # Find the last valid JSON object by progressively closing brackets
    if allow_repair and (cleaned.startswith("{") or cleaned.startswith("[")):
        repair_text = cleaned
        for attempt in range(10):
            # Count unclosed brackets and try to close them
            opens = repair_text.count("{") - repair_text.count("}")
            open_arr = repair_text.count("[") - repair_text.count("]")
            suffix = "]" * max(open_arr, 0) + "}" * max(opens, 0)
            if not suffix:
                break
            try:
                repaired = json.loads(repair_text + suffix)
                logger.warning("Repaired truncated JSON (added %d closing brackets, attempt %d)", len(suffix), attempt)
                if isinstance(repaired, list):
                    dicts = [x for x in repaired if isinstance(x, dict)]
                    if dicts:
                        return dicts[0]
                return repaired
            except json.JSONDecodeError:
                # Remove trailing partial value and retry
                repair_text = repair_text.rsplit(",", 1)[0] if "," in repair_text else repair_text[:-1]
                continue

        # Last resort: find the largest parseable JSON object substring
        # Scan for balanced { ... } blocks from the start
        brace_depth = 0
        last_valid_end = -1
        for i, c in enumerate(cleaned):
            if c == "{":
                brace_depth += 1
            elif c == "}":
                brace_depth -= 1
                if brace_depth == 0:
                    last_valid_end = i + 1
                    break  # Found first complete top-level object
        if last_valid_end > 0:
            try:
                result = json.loads(cleaned[:last_valid_end])
                logger.warning("Extracted first complete JSON object (%d chars)", last_valid_end)
                if isinstance(result, list):
                    dicts = [x for x in result if isinstance(x, dict)]
                    if dicts:
                        return dicts[0]
                return result
            except json.JSONDecodeError:
                pass

    # Show cleaned text in error (not raw <think> output which is useless noise)
    raise LLMParseError(f"Failed to extract JSON from LLM response: {cleaned[:200]}...")


# Module-level singleton
_client: OpenAICompatibleClient | None = None
_client_endpoint_id: int | None = None
_client_thinking_budget: int | None = None


def invalidate_llm_client() -> None:
    """主应用端点配置变化（激活/编辑）后调用：下次 get_llm_client 重建。

    主应用「AI 模型设置」的 activate/patch 端点调用此函数，保证
    分析任务立即使用新配置，无需重启。
    """
    global _client, _client_endpoint_id, _client_thinking_budget
    _client = None
    _client_endpoint_id = None
    _client_thinking_budget = None


def get_llm_client() -> OpenAICompatibleClient:
    """Return LLM client configured from the main app's active text endpoint.

    主应用切换激活端点后（endpoint id 变化），下一次取自动重建 client。
    """
    global _client, _client_endpoint_id, _client_thinking_budget
    from src.db import main_app_bridge

    cfg = main_app_bridge.fetch_active_text_endpoint_sync()
    if not cfg:
        raise ValueError(
            "主应用未配置激活的文本 LLM 端点。请在懒人写作「设定 -> 模型设置」"
            "里配一个文本端点并激活，再运行分析。"
        )
    # 分析引擎均为结构化 JSON 提取/校对任务，不复用对话写作默认的 thinking_budget=2048；
    # 否则 deepseek-v4-flash 等 thinks_by_default 模型会跳过 thinking:disabled，
    # 导致单章卡进 8 分钟+ 慢思考甚至 600s 超时。需要时可用环境变量显式开启。
    thinking_budget = max(0, int(os.environ.get("ANALYSIS_THINKING_BUDGET", "0")))
    if (
        _client is not None
        and _client_endpoint_id == cfg["id"]
        and _client_thinking_budget == thinking_budget
    ):
        return _client

    _client = _construct(cfg, thinking_budget)
    _client_endpoint_id = cfg["id"]
    _client_thinking_budget = thinking_budget
    return _client


def _construct(cfg: dict, thinking_budget: int):
    """按 OpenAI 兼容端点配置构造客户端。"""
    if cfg.get("protocol", "openai") != "openai":
        raise ValueError("仅支持 OpenAI 兼容格式，请重新配置端点")
    from src.infra.openai_client import OpenAICompatibleClient

    return OpenAICompatibleClient(
        base_url=cfg["base_url"],
        api_key=cfg["api_key"],
        model=cfg["model"],
        max_output_tokens=cfg.get("max_output_tokens"),
        capabilities=cfg.get("capabilities"),
        thinking_budget=thinking_budget,
    )


def build_llm_client(thinking_budget: int | None = None):
    """按当前激活端点造一个**不进缓存**的客户端。

    给评测/调参用：`thinking_budget=0` 表示「完全不发 thinking 块」，用来做
    「思考到底值不值这个钱」的 A/B（同模型、同提示词，只差这一个参数）。
    传 None 时与 get_llm_client 取同一个值，但同样不碰缓存。
    """
    from src.db import main_app_bridge

    cfg = main_app_bridge.fetch_active_text_endpoint_sync()
    if not cfg:
        raise ValueError("主应用未配置激活的文本 LLM 端点。")
    if thinking_budget is None:
        thinking_budget = max(0, int(cfg.get("thinking_budget", 2048)))
    return _construct(cfg, max(0, thinking_budget))
