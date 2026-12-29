"""OpenAI 兼容文本客户端：配置由端点管理读取，支持流式与非流式调用。"""
from __future__ import annotations

import contextvars
import functools
import inspect
import json
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from urllib.parse import urlparse

import asyncio

import httpx

from app.core.logging import get_logger
from app.exceptions import BadRequest, MissingApiKey, UpstreamError
from app.utils.llm_json import LLMJSONParseError, parse_llm_json
from shared.llm.quirks import resolve_quirk
from app.services.prompts import (
    AI_ASSIST_PROMPTS,
    INLINE_COMPLETE_SYSTEM_PROMPT,
    NOVEL_SYSTEM_PROMPT,
    scene_split_prompt,
)

logger = get_logger("services.text_model")


# ─── 思考（thinking）策略：单一注入点 ──────────────────
# 2026-09-19 收敛：原先「非流式」和「流式」两处各写一套注入逻辑，且行为不一致
# （一处不管协议都发 disabled，一处只在 openai 发）。同一个概念两种写法，
# 是「同一模型有时好好的、有时返回空」的根源之一。现在统一走下面两个函数。


class EmptyModelResponse(UpstreamError):
    """上游返回成功但正文为空（典型：只吐了思考就结束）。

    必须显式抛出，不能静默完成 —— 否则调用方会把空回复当成功，
    轻则触发无意义重试，重则把空正文写进数据库（已发生：story 69 第 32 章）。
    """


# 正文预算地板：思考与正文共享 max_tokens，短任务给的 300/600 会被思考整段吃掉。
# 1500 的来历是实测（火山 coding plan + glm-5.3-flash，真实摘要提示词）：
# 1024/1200/1536 各 3/3 都能出正文，300/600 必空；取 1500 留出余量。
_THINKING_TEXT_FLOOR = 1500


def _thinking_controllable(cfg: TextModelConfig) -> bool:
    """该端点的模型是否**接受** thinking 控制参数。

    capabilities.disable_thinking=False 表示「这个模型不能关思考」：
    此时连 thinking={"type":"disabled"} 都会被上游 400 拒绝
    （实测 火山 /api/coding + glm-5.3-flash），每次调用白付 2~3 轮重试。
    未探测（None）时按 True 处理，保持历史行为不变。
    """
    return resolve_quirk(getattr(cfg, "capabilities", None), getattr(cfg, "base_url", ""), "disable_thinking") is not False


def _thinking_injectable(cfg: TextModelConfig) -> bool:
    """该端点是否**接受任何** thinking 控制参数。

    `/probe` 探到 `thinking_enabled_ok=False`（连 enabled 都被拒）时返回 False，
    此时一律不注入 —— 否则「关不掉就限额」这条降级策略本身会每次白付一轮 400。
    未探测（None/缺键）按 True 处理，保持历史行为。
    """
    caps = getattr(cfg, "capabilities", None)
    if isinstance(caps, dict) and caps.get("thinking_enabled_ok") is False:
        return False
    return True


def _thinks_by_default(cfg: TextModelConfig) -> bool:
    """该端点的模型是否「不要求也先思考」（探测结果，未探测按 False）。

    未探测时按 False —— 不给没证据的端点白涨输出预算。
    """
    return resolve_quirk(
        getattr(cfg, "capabilities", None), cfg.base_url, "thinks_by_default"
    ) is True


def _reserve_text_room(payload: dict, cfg: TextModelConfig, text_budget: int | None) -> None:
    """给正文留出独立余量 —— 思考与正文共享同一个 max_tokens。

    短任务调用点给的预算很紧（摘要 300、五维打分 600），而**思考没有上限**的模型会先花掉
    这部分：预算被思考吃光时上游返回的是「200 + 正文为空」，调用方只会看到一个空结果。
    实测（火山 /api/coding + glm-5.3-flash，该端点关不掉思考、用户思考预算为 0）：
    真实章节长度的摘要输入下 max_tokens=300/600 拿到空正文，1024~1536 连测 9 次全部正常；
    而同一端点换成短提示词时 300 也能过 —— 输入越长思考越长，紧预算被吃光是概率问题，
    不是必然。抬到地板就是把必然失败的面退回到「模型思考异常长时才失败」。

    这里抬的是**上限**不是花费：模型不产出就不计费。思考**有**显式预算上限的调用
    （tb>0）不经过本函数，那时正文预算本来就独立留好了。真正关掉了思考的调用同样不经过。
    """
    if text_budget is None or text_budget >= _THINKING_TEXT_FLOOR:
        return
    # 总预算不得超过端点输出上限（防严格网关 400）
    payload["max_tokens"] = min(_THINKING_TEXT_FLOOR, _output_cap(cfg))


_REASONING_PARAM_KEYS = ("thinking", "reasoning_effort", "enable_thinking", "thinking_budget")
_EFFORT_ORDER = ("off", "low", "medium", "high")
_EFFORT_HEADROOM = {"off": 0, "low": 1024, "medium": 2048, "high": 4096}


def resolve_reasoning_effort(cfg: TextModelConfig, requested: str | None) -> str:
    """将请求档位（off/low/medium/high/auto）向下钳制到端点已探测支持的能力，绝不静默升档。"""
    req = (requested or "auto").strip().lower()
    if req in ("none", "disabled", "0"):
        req = "off"
    if req not in (*_EFFORT_ORDER, "auto"):
        req = "auto"
    caps = getattr(cfg, "capabilities", None)
    caps_d = caps if isinstance(caps, dict) else {}
    if req == "auto":
        return "off"
    if req == "off":
        return "off" if _thinking_controllable(cfg) else "low"
    # 支持 reasoning_effort 列表时严格向下钳制；未探出列表但 reasoning_effort_supported=True 时允许 low（保守）
    supported_list = caps_d.get("reasoning_efforts")
    if isinstance(supported_list, list) and supported_list:
        allowed = [e for e in _EFFORT_ORDER[1:] if e in supported_list]
        if allowed:
            req_idx = _EFFORT_ORDER.index(req)
            capped = [e for e in allowed if _EFFORT_ORDER.index(e) <= req_idx]
            return capped[-1] if capped else allowed[0]
    if caps_d.get("reasoning_effort_supported") is True:
        # 已确认 low 可用；若用户显式要求 medium/high 而尚未复探列表，也允许透传（400 会剥参降级）
        return req
    if caps_d.get("thinking_enabled_ok") is True and caps_d.get("reasoning_budget_supported") is not False:
        return req
    return "off" if _thinking_controllable(cfg) else "low"


def reasoning_extra_for_effort(cfg: TextModelConfig, effort: str) -> dict | None:
    """按有效档位生成对应的上游参数（reasoning_effort 或 thinking.budget_tokens）。"""
    eff = resolve_reasoning_effort(cfg, effort)
    if eff == "off":
        return None
    caps = getattr(cfg, "capabilities", None)
    caps_d = caps if isinstance(caps, dict) else {}
    if caps_d.get("reasoning_effort_supported") is True:
        return {"reasoning_effort": eff}
    if caps_d.get("thinking_enabled_ok") is True and caps_d.get("reasoning_budget_supported") is not False:
        return {"thinking": {"type": "enabled", "budget_tokens": _EFFORT_HEADROOM.get(eff, 1024)}}
    return None


def reasoning_headroom(effort: str) -> int:
    return _EFFORT_HEADROOM.get((effort or "off").strip().lower(), 0)


def _apply_thinking_policy(
    payload: dict,
    cfg: TextModelConfig,
    *,
    disable_reasoning: bool,
    max_tokens: int | None,
) -> None:
    """就地把思考参数注入 payload —— 全仓唯一的注入点。

    策略（按优先级）：
    0. 端点连 enabled 都拒绝 → 一律不注入（省掉必然的 400）；
    0b. 调用方已显式传入非 none 的 reasoning_effort → 不要再注入冲突的 thinking:disabled；
    1. 调用方要求关思考 + 端点支持关 → disabled（短任务/结构化任务不需要思考）；
    2. 端点**不能**关思考 → 不发 disabled，避免上游拒绝；
    3. 思考开着但**没有**预算上限（关不掉、或模型默认思考）→ 正文预算不足地板时抬到地板，
       否则紧预算会被思考吃光，正文一个 token 都不剩。
    """
    explicit_effort = str(payload.get("reasoning_effort") or "").strip().lower()
    if explicit_effort and explicit_effort not in ("none", "off"):
        if _thinks_by_default(cfg):
            _reserve_text_room(payload, cfg, max_tokens)
        return
    if not _thinking_injectable(cfg):
        payload.pop("thinking", None)
        logger.debug(
            "端点 %s 拒绝一切 thinking 参数，已省略", cfg.display_name or cfg.model
        )
        if _thinks_by_default(cfg):
            _reserve_text_room(payload, cfg, max_tokens)
        return
    controllable = _thinking_controllable(cfg)
    if disable_reasoning and controllable:
        payload["thinking"] = {"type": "disabled"}
        return
    if disable_reasoning and not controllable:
        logger.debug(
            "端点 %s 的模型不支持关闭思考，跳过 disabled（避免上游 400）",
            cfg.display_name or cfg.model,
        )
    if _thinks_by_default(cfg):
        _reserve_text_room(payload, cfg, max_tokens)


def _assert_text_yielded(cfg: TextModelConfig, yielded_any: bool) -> None:
    """流正常结束但正文为空 → 抛错，不许静默 done。"""
    if yielded_any:
        return
    # 同时落一条日志：AppError 的全局 handler 不写日志，只抛不记会让这种故障在服务端不可见
    # （这正是它在库里潜伏到 story 69 第 32 章变成 0 字的原因）。
    logger.warning(
        "上游 %s 返回空正文（no text delta）— 已按失败处理，调用方会看到错误而非空结果",
        cfg.display_name or cfg.model,
    )
    raise EmptyModelResponse(
        f"{cfg.display_name or cfg.model} 返回了空正文"
        "（常见原因：模型把输出预算全用在思考上，或上游只回了思考块）。"
        "请重试；若持续出现，检查该端点是否需要关闭思考。"
    )


def normalize_text_protocol(protocol: str | None) -> str:
    """Normalize supported text protocols, including the legacy quoted default."""
    value = str(protocol or "openai").strip().lower()
    for _ in range(2):
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1].strip()
        else:
            break
    if value != "openai":
        raise BadRequest("不支持的协议类型，仅支持 OpenAI 兼容格式")
    return value


# ─── 配置数据类 ────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class TextModelConfig:
    """一次调用所需的全部参数。

    base_url 会在构造时被规整：去重 trailing slash。
    protocol 固定为 "openai"（/chat/completions 兼容）。
    """

    base_url: str
    model: str
    api_key: str
    display_name: str = ""
    protocol: str = "openai"
    # 思考模式(用户设置)：>0=思考强度预算(如2048/4096/8192), 0=禁用
    thinking_budget: int = 2048
    # 端点级「单次最大输出 tokens」（输出+思考共享）。None=用全局兜底上限。
    # 严格网关会硬校验 max_tokens ≤ 模型输出上限，超限直接 400。
    max_output_tokens: int | None = None
    # 端点探测出的模型能力（见 shared/llm/quirks.py）。None=未探测，按 base_url 猜。
    capabilities: dict | None = None
    # 按任务槽位配置的思考强度（None/"auto" / "off" / "low" / "medium" / "high"）。
    reasoning_effort: str | None = None

    def __post_init__(self) -> None:
        normalize_text_protocol(self.protocol)
        if not self.api_key:
            raise MissingApiKey(self.display_name or "文本模型")
        if not self.base_url:
            raise BadRequest("文本模型 Base URL 不能为空")
        if not self.model:
            raise BadRequest("文本模型 model 不能为空")



def _is_allowed_base_url(base_url: str) -> bool:
    """端点 URL 安全策略：https，或本机 http。"""
    parsed = urlparse(base_url)
    if parsed.scheme == "https" and parsed.netloc:
        return True
    if parsed.scheme != "http":
        return False
    hostname = parsed.hostname or ""
    return hostname in {"localhost", "127.0.0.1", "::1"}


def build_text_config(
    *,
    api_key: str,
    base_url: str,
    model: str,
    display_name: str = "",
    protocol: str = "openai",
    thinking_budget: int = 2048,
    max_output_tokens: int | None = None,
    capabilities: dict | None = None,
    reasoning_effort: str | None = None,
) -> TextModelConfig:
    """构造文本模型配置，做一次性的清洗 + URL 安全校验。"""
    url = (base_url or "").strip().rstrip("/")
    m = (model or "").strip()
    key = (api_key or "").strip()
    proto = normalize_text_protocol(protocol)

    if not url:
        raise BadRequest("Base URL 不能为空")
    if not _is_allowed_base_url(url):
        raise BadRequest("Base URL 仅支持 https，或本机 http 地址")
    if not m:
        raise BadRequest("Model 不能为空")
    if not key:
        raise MissingApiKey(display_name or "文本模型")

    return TextModelConfig(
        base_url=url, model=m, api_key=key,
        display_name=display_name or "文本模型", protocol=proto,
        thinking_budget=thinking_budget,
        max_output_tokens=max_output_tokens,
        capabilities=capabilities,
        reasoning_effort=reasoning_effort,
    )


def _auth_headers(cfg: TextModelConfig) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }


# ─── 输出上限钳制（所有协议发出前统一过这里） ──────────
# 常量单一真相源在 shared/constants.py（分析引擎同样引用）。
from shared.constants import (
    DEFAULT_MAX_OUTPUT_TOKENS_CAP as _DEFAULT_MAX_OUTPUT_TOKENS_CAP,
)
from shared.constants import LONG_FORM_MAX_TOKENS


def _output_cap(cfg: TextModelConfig) -> int:
    """该端点允许的单次 max_tokens 上限（输出 + 思考共享）。"""
    raw = getattr(cfg, "max_output_tokens", None)
    return int(raw) if raw else _DEFAULT_MAX_OUTPUT_TOKENS_CAP


def _clamp_output_tokens(payload: dict, cfg: TextModelConfig) -> None:
    """出口统一钳制：max_tokens 超过端点输出上限时截断（原地修改）。"""
    mt = payload.get("max_tokens")
    if mt is not None:
        payload["max_tokens"] = min(int(mt), _output_cap(cfg))


from shared.llm.errors import LLMAuthError, LLMContentBlocked, LLMInvalidParams
from shared.llm.errors import (
    LLMQuotaError,
    classify_upstream_failure,
    extract_error_reason,
    is_thinking_param_rejection,
)

# 这几类 400 重试毫无意义（重试结果相同），应立即抛人话错误：
# 内容审核拦截 / 鉴权失败 / 欠费 / 参数非法
_NO_RETRY_KINDS = (LLMContentBlocked, LLMAuthError, LLMQuotaError, LLMInvalidParams)


def _raise_classified(status: int, body_text: str):
    """非重试路径：把上游响应翻译成分类错误抛出（保留 UpstreamError 兼容语义）。"""
    classified = classify_upstream_failure(status, body_text)
    raise UpstreamError(str(classified)) from classified



def _extract_content(delta: dict) -> str:
    """
    兼容推理模型（如 mimo / deepseek-r1）和普通模型：
    - 普通模型：内容在 delta["content"]
    - 推理模型：思考过程在 delta["reasoning_content"]，最终答案仍在 delta["content"]
    只取 content，忽略 reasoning_content（内部思考不输出给用户）。
    """
    content = delta.get("content")
    if content:
        return content
    return ""


def _extract_json_array(raw: str) -> list:
    try:
        return parse_llm_json(raw, expect=list)
    except LLMJSONParseError as exc:
        raise UpstreamError("Scene split response did not contain a valid JSON array") from exc


# ─── 用量记录（成本可视化数据源，失败静默） ──────────────
# 一次「逻辑调用」= 从进入调度器到它返回/抛错，内部重试与退避都算在内 —— 作者等的
# 就是这段墙钟时间。起点存在 contextvar 里，由 _usage_accounted 设置，收尾记录时读。
_call_started_ctx: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "llm_call_started", default=None
)


def _elapsed_ms() -> int | None:
    started = _call_started_ctx.get()
    if started is None:
        return None
    return max(0, int((time.monotonic() - started) * 1000))


def _cfg_of(args: tuple, kwargs: dict) -> TextModelConfig | None:
    for value in (*args, *kwargs.values()):
        if isinstance(value, TextModelConfig):
            return value
    return None


def _usage_accounted(fn):
    """给调度器加「耗时 + 失败记账」。

    成功路径不改：耗时由 _record_usage 从 contextvar 读出来，跟 token 记在同一行。
    失败路径补一行 success=False（含错误摘要与耗时）——上游 429/5xx、超时、空正文
    此前只在日志里留一行 warning，账面上完全看不见。

    嵌套调用只由最外层记账（顶层才拿到 token）：流式 400 退避会递归调自己，
    两层都记就会把一次失败记成两条。被打断（GeneratorExit / CancelledError）不算
    失败——那是用户或上层主动停的，记成失败会把「我手动停了」混进失败率。
    """
    is_gen = inspect.isasyncgenfunction(fn)

    def _begin() -> contextvars.Token | None:
        if _call_started_ctx.get() is not None:
            return None  # 已在一次调用的计时里，内层不另起表
        return _call_started_ctx.set(time.monotonic())

    def _end(token: contextvars.Token | None) -> None:
        if token is not None:
            _call_started_ctx.reset(token)

    def _fail(token: contextvars.Token | None, args: tuple, kwargs: dict, exc: Exception) -> None:
        if token is None:
            return  # 内层：交给最外层记，避免一次失败记两条
        cfg = _cfg_of(args, kwargs)
        if cfg is None:
            return
        from app.services.usage_tracker import record_usage

        record_usage(
            provider=cfg.display_name or cfg.protocol,
            model=cfg.model,
            prompt_tokens=0,
            completion_tokens=0,
            duration_ms=_elapsed_ms(),
            success=False,
            error=f"{type(exc).__name__}: {exc}",
        )

    if is_gen:
        @functools.wraps(fn)
        async def agen_wrapper(*args, **kwargs):
            token = _begin()
            try:
                async for chunk in fn(*args, **kwargs):
                    yield chunk
            except Exception as exc:  # noqa: BLE001 记账后原样抛出
                _fail(token, args, kwargs, exc)
                raise
            finally:
                _end(token)

        return agen_wrapper

    @functools.wraps(fn)
    async def coro_wrapper(*args, **kwargs):
        token = _begin()
        try:
            return await fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 记账后原样抛出
            _fail(token, args, kwargs, exc)
            raise
        finally:
            _end(token)

    return coro_wrapper


def _record_usage(cfg: TextModelConfig, prompt_tokens: int, completion_tokens: int) -> None:
    if prompt_tokens + completion_tokens <= 0:
        return
    from app.services.usage_tracker import record_usage

    record_usage(
        provider=cfg.display_name or cfg.protocol,
        model=cfg.model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        duration_ms=_elapsed_ms(),
    )


def _record_usage_from_openai(cfg: TextModelConfig, usage: dict | None) -> None:
    if not usage:
        return
    _record_usage(
        cfg,
        usage.get("prompt_tokens") or 0,
        usage.get("completion_tokens") or 0,
    )


# ─── 流式重试 ────────────────────────────────────────
_STREAM_RETRIES = 2
_STREAM_RETRY_DELAY = 2.0
_STREAM_IDLE_TIMEOUT = 60.0  # 连续无有效 token 的秒数

# 非流式调用（complete_chat 等）退避重试：最多 2 次，间隔 0.5s / 1.5s
_COMPLETE_RETRIES = 2
_COMPLETE_BACKOFF = (0.5, 1.5)


@_usage_accounted
async def _stream_chat_completions(
    payload: dict,
    cfg: TextModelConfig,
    *,
    timeout: float = 600,
    _strip_reasoning_params: bool = False,
) -> AsyncGenerator[str, None]:
    """带重试和空闲超时的流式调用（协议调度器）。

    - OpenAI 兼容：POST {base_url}/chat/completions

    心跳口径：只要上游还在持续吐 SSE 行（content 或 reasoning_content），
    就视为存活；推理模型（mimo / deepseek-r1 等）思考阶段没有 content 但
    会持续输出 reasoning_content，不应被误判为空闲超时。

    注意：reasoning_content 是模型内部思考过程，不可作为输出。
    推理模型如果只输出了 reasoning 而 content 为空，说明 max_tokens
    不够或模型异常，应静默结束（由上层处理空结果）。

    _strip_reasoning_params: 内部使用，当上游 API 不识别禁用推理的参数
    返回 400 时，自动去掉这些参数重试一次。
    """

    # OpenAI 兼容协议
    last_exc: Exception | None = None
    yielded_any = False  # H7：已下发内容后断连不重试，避免客户端收到重复内容
    _stream_payload = {
        **payload,
        # include_usage：SSE 最后一帧带 token 用量（成本可视化数据源）；
        # 不识别该参数的端点会静默忽略
        "stream_options": {"include_usage": True},
    }
    _clamp_output_tokens(_stream_payload, cfg)
    for attempt in range(1, _STREAM_RETRIES + 2):
        try:
            import time

            last_activity_time = time.monotonic()
            has_reasoning = False
            _usage = {}
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    f"{cfg.base_url}/chat/completions",
                    json=_stream_payload,
                    headers=_auth_headers(cfg),
                ) as resp:
                    # 上游返回 400：先分类，拦截类直接抛人话错误；
                    # 其余沿用「去掉 thinking 参数重试一次」的兜底
                    if resp.status_code == 400 and not _strip_reasoning_params:
                        body = await resp.aread()
                        body_text = body.decode("utf-8", errors="replace")
                        classified = classify_upstream_failure(400, body_text)
                        if isinstance(classified, _NO_RETRY_KINDS):
                            logger.warning(
                                "上游 %s 400（%s），不重试: %s",
                                cfg.display_name, type(classified).__name__, body_text[:200],
                            )
                            raise UpstreamError(str(classified)) from classified
                        has_r_param = any(k in payload for k in _REASONING_PARAM_KEYS)
                        if has_r_param and is_thinking_param_rejection(body_text):
                            logger.warning(
                                "上游 %s 返回 400，尝试去掉推理参数重试: %s",
                                cfg.display_name,
                                body_text[:200],
                            )
                            stripped = {
                                k: v for k, v in payload.items()
                                if k not in _REASONING_PARAM_KEYS
                            }
                            async for delta in _stream_chat_completions(
                                stripped, cfg, timeout=timeout, _strip_reasoning_params=True,
                            ):
                                yield delta
                            return
                        raise UpstreamError(
                            f"上游返回 HTTP 400：{extract_error_reason(body_text) or '请求被拒绝'}"
                        ) from classified
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        now = time.monotonic()
                        if now - last_activity_time > _STREAM_IDLE_TIMEOUT:
                            raise UpstreamError(
                                f"上游 {cfg.display_name} 连续 {_STREAM_IDLE_TIMEOUT:.0f} 秒未返回有效内容，可能不支持此类输入"
                            )
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            # 不能 return：OpenAI 规范用 [DONE] 正常收尾，一旦在这里 return
                            # 就会跳过下面的用量记录与「空正文守卫」，于是
                            # 「HTTP 200 + 0 字 + 无报错」在 OpenAI 端点上原样存活
                            # （对抗性审查实测：只有 reasoning_content 时静默结束）。
                            # break 出 for 让流程走到统一的收尾段。
                            break
                        try:
                            data = json.loads(data_str)
                            if data.get("usage"):
                                _usage = data["usage"]
                                continue
                            delta = data["choices"][0].get("delta", {})
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                        # 推理模型的 reasoning_content 也算存活信号，
                        # 但绝不下发到前端（思考过程不可暴露给用户）。
                        if delta.get("reasoning_content"):
                            has_reasoning = True
                            last_activity_time = now
                        content = _extract_content(delta)
                        if content:
                            yielded_any = True
                            yield content
                            last_activity_time = now
            # 流正常结束（非重试循环退出）
            _record_usage_from_openai(cfg, _usage)
            # 如果推理模型只有 reasoning 无 content，记录警告；有正文时不能误报。
            if has_reasoning and not yielded_any:
                logger.warning(
                    "推理模型 %s 流结束但无 content 输出（仅 reasoning），"
                    "可能 max_tokens 不足或模型异常",
                    cfg.display_name,
                )
            # 正文为空绝不当成功返回（原先只记 warning 就 return，调用方会以为成功）
            _assert_text_yielded(cfg, yielded_any)
            return
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            last_exc = exc
            logger.warning(
                "stream attempt %d/%d upstream HTTP %d: %s",
                attempt, _STREAM_RETRIES + 1, status,
                (exc.response.text[:200] if exc.response is not None else ""),
            )
            if yielded_any:
                raise UpstreamError(
                    f"上游返回 {status}（已输出部分内容，不重试以免重复）"
                ) from exc
            if status == 429 or 500 <= status < 600:
                if attempt <= _STREAM_RETRIES:
                    delay = _STREAM_RETRY_DELAY * attempt
                    retry_after = exc.response.headers.get("retry-after") if exc.response is not None else None
                    if retry_after:
                        try:
                            delay = max(delay, float(retry_after))
                        except ValueError:
                            pass
                    await asyncio.sleep(delay)
                    continue
            raise UpstreamError(f"上游返回 HTTP {status}") from exc
        except httpx.RemoteProtocolError as exc:
            last_exc = exc
            logger.warning(
                "stream attempt %d/%d failed: %s",
                attempt,
                _STREAM_RETRIES + 1,
                exc,
            )
            # H7：已下发过内容则不重试（从头重发会让客户端收到重复内容并存入数据库）
            if yielded_any:
                raise UpstreamError(
                    f"上游连接中断（已输出部分内容，不重试以免重复）: {exc}"
                ) from exc
            if attempt <= _STREAM_RETRIES:
                await asyncio.sleep(_STREAM_RETRY_DELAY)
            continue
        except UpstreamError:
            raise
    raise UpstreamError(f"上游连接中断（已重试 {_STREAM_RETRIES} 次）: {last_exc}")



# ─── 非流式调用（大纲分析等短任务） ──────────────────
@_usage_accounted
async def _complete_with_payload(
    payload: dict,
    cfg: TextModelConfig,
    *,
    timeout: float = 180,
    _strip_reasoning_params: bool = False,
) -> str:
    """非流式调用调度器：根据协议分发到对应实现。"""

    # OpenAI 兼容协议：输出上限钳制（防严格端点对超限 max_tokens 返回 400）
    _clamp_output_tokens(payload, cfg)

    # OpenAI 兼容协议：有限退避重试（5xx / 429 / 超时）
    last_exc: Exception | None = None
    for attempt in range(1, _COMPLETE_RETRIES + 2):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{cfg.base_url}/chat/completions",
                    json=payload,
                    headers=_auth_headers(cfg),
                )
                try:
                    resp.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    status = resp.status_code
                    # 400 若为思考/推理参数被拒：剥掉全部推理参数重试一次，再走分类。
                    if (
                        status == 400
                        and not _strip_reasoning_params
                        and any(k in payload for k in _REASONING_PARAM_KEYS)
                        and is_thinking_param_rejection(resp.text)
                    ):
                        stripped = {k: v for k, v in payload.items() if k not in _REASONING_PARAM_KEYS}
                        logger.warning(
                            "上游 %s 非流式 400，去掉推理参数重试",
                            cfg.display_name or cfg.model,
                        )
                        return await _complete_with_payload(
                            stripped, cfg, timeout=timeout, _strip_reasoning_params=True,
                        )
                    # 非重试性 4xx（非 429）直接转 UpstreamError，不重试；
                    # 拦截类（内容审核/鉴权/欠费/参数非法）抛人话错误
                    if 400 <= status < 500 and status != 429:
                        classified = classify_upstream_failure(status, resp.text)
                        if isinstance(classified, _NO_RETRY_KINDS):
                            raise UpstreamError(str(classified)) from exc
                        raise UpstreamError(
                            f"上游返回 HTTP {status}："
                            f"{extract_error_reason(resp.text) or '上游未返回标准错误信息'}"
                        ) from exc
                    last_exc = exc
                    logger.warning(
                        "complete attempt %d/%d upstream HTTP %d: %s",
                        attempt, _COMPLETE_RETRIES + 1, status, resp.text[:200],
                    )
                    if attempt <= _COMPLETE_RETRIES:
                        delay = _COMPLETE_BACKOFF[attempt - 1]
                        retry_after = resp.headers.get("retry-after")
                        if status in (429, 503) and retry_after:
                            try:
                                delay = max(delay, float(retry_after))
                            except ValueError:
                                pass
                        await asyncio.sleep(delay)
                    continue
                data = resp.json()
                msg = data["choices"][0]["message"]
                _record_usage_from_openai(cfg, data.get("usage"))
                text = msg.get("content") or ""
                if not text.strip():
                    # 空正文绝不当成功返回（可能只回了 reasoning；重试由上层决定）
                    raise EmptyModelResponse(
                        f"{cfg.display_name or cfg.model} 返回了空正文"
                        "（常见原因：输出预算全被思考占用）。请重试。"
                    )
                return text
        except httpx.TimeoutException as exc:
            last_exc = exc
            logger.warning(
                "complete attempt %d/%d timeout: %s",
                attempt, _COMPLETE_RETRIES + 1, exc,
            )
            if attempt <= _COMPLETE_RETRIES:
                await asyncio.sleep(_COMPLETE_BACKOFF[attempt - 1])
            continue
        except asyncio.TimeoutError as exc:
            last_exc = exc
            logger.warning(
                "complete attempt %d/%d timeout: %s",
                attempt, _COMPLETE_RETRIES + 1, exc,
            )
            if attempt <= _COMPLETE_RETRIES:
                await asyncio.sleep(_COMPLETE_BACKOFF[attempt - 1])
            continue
        except httpx.RemoteProtocolError as exc:
            last_exc = exc
            logger.warning(
                "complete attempt %d/%d protocol error: %s",
                attempt, _COMPLETE_RETRIES + 1, exc,
            )
            if attempt <= _COMPLETE_RETRIES:
                await asyncio.sleep(_COMPLETE_BACKOFF[attempt - 1])
            continue
        except UpstreamError:
            raise
    # 最终失败：统一转 UpstreamError（HTTP 502 语义）
    if isinstance(last_exc, (httpx.TimeoutException, asyncio.TimeoutError)):
        raise UpstreamError("上游超时（已重试 2 次）") from last_exc
    if isinstance(last_exc, httpx.HTTPStatusError):
        status = last_exc.response.status_code
        raise UpstreamError(f"上游返回 {status}（已重试 2 次）") from last_exc
    raise UpstreamError(f"上游连接中断（已重试 2 次）: {last_exc}") from last_exc


async def complete_chat(
    messages: list[dict],
    cfg: TextModelConfig,
    *,
    timeout: float = 180,
    max_tokens: int = 4096,
    response_format: dict | None = None,
    extra_body: dict | None = None,
    disable_reasoning: bool = False,
) -> str:
    """非流式调用，直接返回完整响应文本。

    用于大纲生成、偏离检测等不需要流式输出的短任务。
    仅支持 OpenAI 兼容协议。
    """
    payload = {
        "model": cfg.model,
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
    }
    if response_format is not None:
        payload["response_format"] = response_format
    if extra_body:
        payload.update(extra_body)
    if payload.get("thinking") is None:
        _apply_thinking_policy(
            payload, cfg, disable_reasoning=disable_reasoning, max_tokens=max_tokens
        )
    return await _complete_with_payload(payload, cfg, timeout=timeout)


# ─── 流式聊天 ────────────────────────────────────────
async def chat_stream(
    messages: list[dict],
    cfg: TextModelConfig,
    *,
    timeout: float = 600,
) -> AsyncGenerator[str, None]:
    payload = {
        "model": cfg.model,
        "messages": [{"role": "system", "content": NOVEL_SYSTEM_PROMPT}] + messages,
        "stream": True,
        "max_tokens": LONG_FORM_MAX_TOKENS,
    }
    async for token in _stream_chat_completions(payload, cfg, timeout=timeout):
        yield token


async def _first_token_guard(
    source: AsyncGenerator[str, None], timeout: float,
) -> AsyncGenerator[str, None]:
    """Fail fast when the upstream never yields content; release the stream."""
    iterator = source.__aiter__()
    try:
        first = await asyncio.wait_for(iterator.__anext__(), timeout=timeout)
    except StopAsyncIteration:
        return
    except asyncio.TimeoutError as exc:
        try:
            await iterator.aclose()
        except Exception:  # noqa: BLE001 关闭失败不能盖住真正的超时
            pass
        raise UpstreamError(f"上游首字超时（>{timeout:.0f}s）") from exc
    yield first
    async for chunk in iterator:
        yield chunk


async def stream_with_system(
    messages: list[dict],
    cfg: TextModelConfig,
    *,
    system_prompt: str,
    timeout: float = 600,
    max_tokens: int | None = None,
    disable_reasoning: bool = False,
    first_token_timeout: float | None = None,
    response_format: dict | None = None,
    extra_body: dict | None = None,
) -> AsyncGenerator[str, None]:
    """（2026-09-22）外层计时：每次调用的首字/总耗时与输出量进日志。

    速度问题此前只能靠拼时间轴反推（日志只有请求时刻）——加这一行后，
    「这章为什么慢」可以直接从日志读出每次调用的耗时分布。
    """
    import time as _t

    _t0 = _t.monotonic()
    _first: float | None = None
    _chars = 0
    source = _stream_with_system_inner(
        messages, cfg, system_prompt=system_prompt, timeout=timeout,
        max_tokens=max_tokens, disable_reasoning=disable_reasoning,
        response_format=response_format, extra_body=extra_body,
    )
    if first_token_timeout:
        source = _first_token_guard(source, first_token_timeout)
    try:
        async for _chunk in source:
            if _first is None:
                _first = _t.monotonic() - _t0
            _chars += len(_chunk)
            yield _chunk
    finally:
        logger.info(
            "llm调用 model=%s 首字=%.1fs 总=%.1fs 输出=%d字",
            getattr(cfg, "model", "?"), _first if _first is not None else -1.0,
            _t.monotonic() - _t0, _chars,
        )


async def _stream_with_system_inner(
    messages: list[dict],
    cfg: TextModelConfig,
    *,
    system_prompt: str,
    timeout: float = 600,
    max_tokens: int | None = None,
    disable_reasoning: bool = False,
    response_format: dict | None = None,
    extra_body: dict | None = None,
) -> AsyncGenerator[str, None]:
    """通用流式调用，可定制 system prompt（用于 ai-assist / inline-complete）。

    max_tokens 给短任务设上限，能让推理模型主动收敛思考时间。

    disable_reasoning=True 时，尝试关闭推理模型的思考模式。
    推理模型做补全/润色等短任务时思考过程是纯浪费：
    浪费 token、增加延迟、还可能占满 max_tokens 导致无 content 输出。
    通过在 payload 中加 reasoning_effort="none" 等参数来禁用；
    不识别这些参数的模型会静默忽略，不影响正常模型。
    """
    payload: dict = {
        "model": cfg.model,
        "messages": [{"role": "system", "content": system_prompt}] + messages,
        "stream": True,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if response_format is not None:
        payload["response_format"] = response_format
    if extra_body:
        payload.update(extra_body)
    # 思考策略：统一走 _apply_thinking_policy（显式 thinking/extra_body 优先，与 complete_chat 一致）
    if payload.get("thinking") is None:
        _apply_thinking_policy(
            payload, cfg, disable_reasoning=disable_reasoning, max_tokens=max_tokens
        )
    async for token in _stream_chat_completions(payload, cfg, timeout=timeout):
        yield token


async def generate_novel(
    messages: list[dict],
    cfg: TextModelConfig,
    *,
    timeout: float = 600,
) -> str:
    full_messages = [{"role": "system", "content": NOVEL_SYSTEM_PROMPT}] + messages + [
        {
            "role": "user",
            "content": "请根据我们的讨论，创作这一话的完整小说内容。请直接输出小说正文。",
        }
    ]
    payload = {
        "model": cfg.model,
        "messages": full_messages,
        "stream": False,
        "max_tokens": LONG_FORM_MAX_TOKENS,
    }
    return await _complete_with_payload(payload, cfg, timeout=timeout)


async def split_scenes(
    chapter_text: str,
    cfg: TextModelConfig,
    *,
    character_profiles: str = "",
    page_count: int = 10,
    timeout: float = 120,
) -> list[str]:
    prompt = scene_split_prompt(page_count)
    if character_profiles:
        prompt += f"\n\n以下是角色外貌设定，分镜描述中必须严格匹配这些外貌特征：\n{character_profiles}"
    payload = {
        "model": cfg.model,
        "messages": [
            {
                "role": "system",
                "content": (
                    f"你是漫画分镜专家。输出JSON数组，恰好{page_count}个元素，"
                    "每个元素是一页漫画（包含4-6个分镜格，最少4格），不是单个格子。"
                    "绝对不要把一个格子作为一个数组元素，也不要每页只给3个或更少的格子。"
                ),
            },
            {
                "role": "user",
                "content": f"【小说章节正文】\n{chapter_text}\n\n【分镜要求】\n{prompt}",
            },
        ],
        "stream": False,
    }
    raw = await _complete_with_payload(payload, cfg, timeout=timeout)

    scenes = _extract_json_array(raw)
    if not isinstance(scenes, list) or not all(isinstance(s, str) for s in scenes):
        raise UpstreamError("Scene split response must be a JSON array of strings")
    if len(scenes) != page_count:
        raise UpstreamError(f"Expected {page_count} scenes, got {len(scenes)}")
    return scenes


# ─── 便捷封装：选区 AI 助手 ──────────────────────────
# 各 action 的 max_tokens 上限：
# 给短任务设上限能：
# 1) 让推理模型主动收敛思考预算（reasoning_content 段落更短）
# 2) 防止模型一不小心写飞，节省成本
# 单位是 token，中文约 1.5-2 字/token
_AI_ASSIST_MAX_TOKENS: dict[str, int] = {
    "polish": 800,    # 润色：原文长度上下浮动
    "rewrite": 800,
    "longer": 1200,   # 扩写：约 2 倍原文
    "shorter": 400,   # 缩写：约半原文
    "continue": 600,  # 续写：200-400 字
}


async def stream_ai_assist(
    action: str,
    text: str,
    context: str,
    cfg: TextModelConfig,
    *,
    style_constraint: str = "",
    canon_block: str = "",
    target_words: int | None = None,
) -> AsyncGenerator[str, None]:
    if action not in AI_ASSIST_PROMPTS:
        raise BadRequest(f"Unknown action: {action}")
    if not text and action != "continue":
        raise BadRequest("text is required")
    if action == "continue" and not (text or context):
        raise BadRequest("text or context is required for continue")

    system_prompt = AI_ASSIST_PROMPTS[action]
    if action == "continue" and target_words:
        # 选区续写的系统提示词写死了 200-400 字；不覆盖它，用户消息里的目标字数会被压回去。
        system_prompt = system_prompt.replace(
            "控制在 200-400 字；",
            f"写满约 {target_words} 字，分 3–5 段推进；",
        )
        system_prompt += f"\n本次目标字数以用户的 {target_words} 字为准。"
    if style_constraint:
        system_prompt = system_prompt + "\n\n" + style_constraint
    if canon_block:
        system_prompt = system_prompt + "\n\n" + canon_block
    # 去AI味规则（单一来源 deai_rules）：按动作取对应规则块，
    # 摘要不注入创作规则，选区改写只注入通用底线，避免把整份长篇规则塞进短操作。
    from app.services.deai_rules import style_rules_for_action

    rules_block = style_rules_for_action(action)
    if rules_block:
        system_prompt = system_prompt + "\n\n" + rules_block
    if action == "continue":
        if target_words:
            user_content = (
                f"已写好的正文：\n\n{text or context}\n\n"
                f"请续写并写满本章，目标约 {target_words} 字：分 3–5 段推进，"
                "写到目标附近再收尾，不要只写一段就停。"
            )
        else:
            user_content = f"已写好的正文：\n\n{text or context}\n\n请直接续写下一段："
    elif context:
        user_content = f"前文背景（仅供参考，不用改写它）：\n{context}\n\n需要处理的目标段落：\n{text}"
    else:
        user_content = text

    max_tokens = _AI_ASSIST_MAX_TOKENS.get(action, 800)
    if action in ("longer", "shorter"):
        size = len("".join(text.split()))
        if size < (30 if action == "shorter" else 10):
            yield text
            return
        # 扩写允许 1.2x–3x，缩写允许 0.25x–0.95x；超上限先压缩/精简重试，再超限只截断交付。
        if action == "longer":
            low_chars, limit, goal = round(size * 1.2), round(size * 3.0), size * 2
            range_label = f"扩写后字数必须在 {low_chars}–{limit} 字之间"
        else:
            low_chars, limit, goal = max(8, round(size * 0.25)), max(10, round(size * 0.95)), max(8, size // 2)
            range_label = f"精简后字数必须在 {low_chars}–{limit} 字之间，且明显短于原文 {size} 字"
        # 中文 1 字约 0.7–1.5 token，给 3 倍上限并留最小 512，避免 max_tokens 截断或模型余量不足。
        max_tokens = min(_output_cap(cfg), max(512, limit * 3 + 128))
        base_sys = (
            system_prompt
            + f"\n仅处理选区原文这一段：{range_label}，目标约 {goal} 字。"
            "不得续写后文、不得引入新桥段或复制相邻段落，保留分段，只输出处理后的文本，不要解释。"
        )
        base_user = f"【选区原文】\n{text}"
        if context:
            base_user += f"\n【相邻段落，仅用于衔接，不得输出】\n{context}"

        async def _collect(user_msg: str, sys_prompt: str) -> str:
            buf: list[str] = []
            async for delta in stream_with_system(
                [{"role": "user", "content": user_msg}],
                cfg,
                system_prompt=sys_prompt,
                max_tokens=max_tokens,
                disable_reasoning=True,
                first_token_timeout=45,
                timeout=120,
            ):
                buf.append(delta)
            return "".join(buf).strip()

        def in_bounds(value: str) -> bool:
            c = len("".join(value.split()))
            if action == "longer":
                return low_chars <= c <= limit
            return max(4, round(size * 0.15)) <= c <= limit and c < size

        candidate = await _collect(base_user, base_sys)
        if candidate and not in_bounds(candidate):
            prev_count = len("".join(candidate.split()))
            retry_sys = base_sys + f"\n上次输出了 {prev_count} 字，篇幅不合格。这次务必把字数严格控制在要求区间内。"
            retry_user = (
                f"【需要{('扩写' if action == 'longer' else '压缩精简')}的原文】\n{candidate}\n\n"
                f"参考原选区（不要超出其情节范围）：\n{text}"
            )
            retried = await _collect(retry_user, retry_sys)
            # 采用更接近目标区间的结果
            def distance(value: str) -> float:
                c = len("".join(value.split()))
                if c < low_chars:
                    return low_chars - c + 100
                if action == "longer" and c > limit:
                    return c - limit + 100
                if action == "shorter" and c >= size:
                    return size - low_chars + 100
                return 0

            if retried and len("".join(retried.split())) >= 4 and (
                distance(retried) <= distance(candidate)
            ):
                candidate = retried

        # 仍超上限：按句末标点截断到 ≤limit，交付可用文本而不报错
        if len("".join(candidate.split())) > limit:
            candidate = _truncate_at_sentence(candidate, limit)

        final_count = len("".join(candidate.split()))
        if final_count < 4:
            raise BadRequest("模型返回的篇幅不符合选区要求，已保留原文，请重试")
        if action == "longer" and final_count <= size:
            raise BadRequest("模型返回的篇幅不符合选区要求，已保留原文，请重试")
        if action == "shorter" and final_count >= size:
            raise BadRequest("模型返回的篇幅不符合选区要求，已保留原文，请重试")
        yield candidate
        return
    if action == "continue" and target_words:
        # 中文实际约 0.7–0.8 字/token；给足 2.2 倍再按端点输出上限钳制。
        max_tokens = min(_output_cap(cfg), max(600, int(target_words * 2.2)))

    async for delta in stream_with_system(
        [{"role": "user", "content": user_content}],
        cfg,
        system_prompt=system_prompt,
        max_tokens=max_tokens,
        disable_reasoning=True,
    ):
        yield delta


def _truncate_at_sentence(text: str, limit: int) -> str:
    """在非空白字符数不超过 limit 的前提下，尽量在句末标点处截断。"""
    cut = 0
    nonspace = 0
    last_punct_end = 0
    for i, ch in enumerate(text):
        if not ch.isspace():
            nonspace += 1
        cut = i + 1
        if ch in "。！？；.!?":
            last_punct_end = i + 1
        if nonspace > limit:
            cut = i
            break
    head = text[:cut].rstrip()
    if last_punct_end and last_punct_end <= cut:
        punct_head = text[:last_punct_end].rstrip()
        if len("".join(punct_head.split())) >= limit * 0.5:
            return punct_head
    return head


async def stream_inline_complete(
    before: str,
    after: str,
    cfg: TextModelConfig,
) -> AsyncGenerator[str, None]:
    if not before:
        raise BadRequest("before is required")
    user_content = (
        f"【before】\n{before[-1500:]}\n\n"
        f"【after】\n{after[:200] or '（无）'}\n\n"
        "请输出补全文字（仅 1~2 句、不超过 60 字）："
    )
    # inline-complete 要求 60 字内，给 80 token 对普通模型已足够；
    # 推理模型做补全小任务是纯浪费（思考耗时长+token多+可能无content输出），
    # 直接禁用推理模式。
    async for delta in stream_with_system(
        [{"role": "user", "content": user_content}],
        cfg,
        system_prompt=INLINE_COMPLETE_SYSTEM_PROMPT,
        max_tokens=80,
        disable_reasoning=True,
    ):
        yield delta
