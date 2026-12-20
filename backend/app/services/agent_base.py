"""Agent 统一基座（基于 pydantic-ai V2）。

设计目标：
- 从项目的 TextModelConfig（llm_endpoints 表）构造 pydantic-ai 模型，
  支持 OpenAI 兼容端点（DeepSeek/Ollama/任意中转）。
- 用 pydantic-ai 的原生 function calling 替代手写文本协议 ReACT。
- 统一错误包装：LLM/工具异常 → UpstreamError，与现有异常体系一致。
- 保留 ReactStep trace 结构（前端 PredictionPanel 依赖），从消息历史还原。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import RetryPromptPart
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from app.core.logging import get_logger
from app.exceptions import UpstreamError
from app.services.text_model import TextModelConfig

logger = get_logger("services.agent_base")

# 上游异常详情只进日志，不回传给客户端（可能包含 URL、请求体或密钥片段）。
AGENT_ERROR_MESSAGE = "AI 暂时无法回复，请稍后重试。"

DepsT = TypeVar("DepsT")


# ─── ReACT trace（与前端 PredictionPanel 契约，保持兼容） ────
@dataclass
class ReactStep:
    """ReACT 单步推理记录。"""

    thought: str = ""
    action: str = ""
    observation: str = ""


@dataclass
class AgentRunResult:
    """一次 Agent 运行的统一结果。"""

    output: Any = None
    react_trace: list[ReactStep] = field(default_factory=list)


# ─── 模型构造 ─────────────────────────────────────────
def build_agent_model(cfg: TextModelConfig):
    """从项目 TextModelConfig 构造 pydantic-ai 模型。"""
    return OpenAIChatModel(
        cfg.model,
        provider=OpenAIProvider(base_url=cfg.base_url, api_key=cfg.api_key),
    )


# ─── 统一 Agent 工厂 ───────────────────────────────────
def create_agent(
    cfg: TextModelConfig,
    *,
    instructions: str | list[str] | None = None,
    output_type: type[BaseModel] | None = None,
    tools: list[Any] | None = None,
    capabilities: list[Capability] | None = None,
    deps_type: type | None = None,
    retries: int = 1,
    enable_tool_guard: bool = True,
    max_tokens: int = 4096,
) -> Agent:
    """构造 agent。

    tools：已用 @agent.tool 装饰器注册过的工具函数列表（V2 原生方式），
    通过 capabilities 打包传入。
    enable_tool_guard：启用 FailureTracker（连续失败跳过）+ 失败文案，
    防烧 token 且失败对用户可见。
    max_tokens：单次回复输出上限。写长正文（整章）的场景需要调大。

    循环步数上限通过 run_agent / stream_agent 的 request_limit 控制
    （每次 model request 算一步）。
    """
    from app.services.tool_guard import make_tool_guard_capability
    from app.services.text_model import _apply_thinking_policy, _output_cap

    payload = {'max_tokens': min(max_tokens, _output_cap(cfg))}
    _apply_thinking_policy(payload, cfg, disable_reasoning=cfg.thinking_budget <= 0,
                           max_tokens=payload['max_tokens'])
    model_settings = {'max_tokens': payload.pop('max_tokens')}
    if payload:
        model_settings['extra_body'] = payload

    model = build_agent_model(cfg)
    caps: list[Capability] = list(capabilities or [])
    if tools:
        caps.append(Capability(tools=tools))
    if enable_tool_guard:
        caps.append(make_tool_guard_capability())
    return Agent(
        model,
        output_type=output_type or str,
        instructions=instructions,
        deps_type=deps_type or object,
        retries=retries,
        model_settings=model_settings,
        capabilities=caps or None,
    )


async def run_agent(
    agent: Agent,
    prompt: str,
    *,
    deps: Any = None,
    tool_calls_limit: int = 12,
    request_limit: int = 30,
) -> AgentRunResult:
    """运行 agent，统一异常包装 + trace 收集。

    防失控：FailureTracker（连续失败跳过，见 create_agent）
    + UsageLimits（工具调用数 / 请求数硬性封顶）。
    返回 AgentRunResult(output, react_trace)。
    """
    from app.services.tool_guard import build_usage_limits

    try:
        result = await agent.run(
            prompt,
            deps=deps,
            usage_limits=build_usage_limits(
                tool_calls_limit=tool_calls_limit,
                request_limit=request_limit,
            ),
        )
    except Exception as exc:
        logger.warning("agent run failed: %s", exc)
        raise UpstreamError(AGENT_ERROR_MESSAGE) from exc
    return AgentRunResult(output=result.output, react_trace=_collect_trace(result))


# ─── 流式 Agent 运行（SSE 场景：对话/长任务展示思考过程） ──
async def stream_agent(
    agent: Agent,
    prompt: str,
    *,
    deps: Any = None,
    history_text: str = "",
    tool_calls_limit: int = 12,
    request_limit: int = 30,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncGenerator[dict, None]:
    """流式运行 agent，yield 统一事件（供 SSE 转发）。

    history_text：此前对话的文本摘要（压缩后），拼进 prompt 延续多轮
    （pydantic-ai 的 message_history 参数与流式工具循环组合有内部断言问题，
    用文本内嵌历史更稳妥）。

    事件类型：
      {"type": "thinking"}           思考/规划中
      {"type": "tool_start", "name"} 工具调用开始
      {"type": "tool_result", "name", "content"} 工具结果（截断）
      {"type": "delta", "text"}      最终回复文本增量
      {"type": "done", "answer"}     完成（含完整回复）

    cancel_check：可选的客户端断开检查。返回 True 时立即退出，且不再发送
    error/done，避免用户点击停止后后端继续消耗模型请求。
    """
    from app.services.tool_guard import build_usage_limits

    full_prompt = f"{history_text}\n\n{prompt}".strip() if history_text else prompt
    collected: list[str] = []

    async def is_cancelled() -> bool:
        if cancel_check is None:
            return False
        try:
            return bool(await cancel_check())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # 断开检查失败不应中断正常回复，记录后按未取消处理。
            logger.debug("agent cancel check failed: %s", exc)
            return False

    try:
        async with agent.run_stream_events(
            full_prompt,
            deps=deps,
            usage_limits=build_usage_limits(
                tool_calls_limit=tool_calls_limit,
                request_limit=request_limit,
            ),
        ) as stream:
            async for ev in stream:
                if await is_cancelled():
                    return
                name = type(ev).__name__
                if name == "FunctionToolCallEvent":
                    part = getattr(ev, "part", None)
                    tool_name = getattr(part, "tool_name", "") if part else ""
                    args = getattr(part, "args", "") if part else ""
                    yield {"type": "tool_start", "name": tool_name, "args": str(args)[:200]}
                elif name == "FunctionToolResultEvent":
                    # pydantic-ai 2.22+：工具返回值在 ev.part.content；
                    # ev.content 是发给模型的后续内容（通常为空）。以 part 为准，旧字段兜底。
                    part = getattr(ev, "part", None)
                    tool_name = getattr(part, "tool_name", "") if part else ""
                    raw = getattr(part, "content", None) if part else None
                    if raw is None:
                        raw = getattr(ev, "content", "") or ""
                    content = str(raw)
                    # 失败判定用结构化信号：工具抛异常 → RetryPromptPart（框架语义，
                    # 不猜文案）；tool_guard 跳过时附加 ⚠ 标记作兜底。
                    failed = isinstance(part, RetryPromptPart) or (
                        "⚠" in content and ("失败" in content or "不可用" in content)
                    )
                    yield {
                        "type": "tool_result",
                        "name": tool_name,
                        # 普通工具只展示摘要；检测报告要完整交给前端工件。
                        # 否则报告写「7 处问题」却只露前三条，作者无从核对。
                        "content": content[:4000 if tool_name in ("check_chapter", "check_appeal") else 400],
                        "failed": failed,
                    }
                elif name == "PartStartEvent":
                    # 首个文本 chunk 通过 PartStartEvent.part.content 发出
                    # （见 pydantic_ai._parts_manager.handle_text_delta），
                    # 不处理会丢掉每条回复的开头一段文字。
                    part = getattr(ev, "part", None)
                    if part is None:
                        continue
                    ptype = type(part).__name__
                    if ptype == "ThinkingPart":
                        # 推理模型的内部思考不属于用户可见内容，不能通过 SSE 泄漏。
                        continue
                    if ptype == "TextPart":
                        text = getattr(part, "content", "") or ""
                        if text:
                            collected.append(text)
                            yield {"type": "delta", "text": text}
                elif name == "PartDeltaEvent":
                    # delta 是 PartDelta 子类：TextPartDelta 才是最终文本；
                    # ThinkingPartDelta（推理模型思考过程）绝不能输出给用户
                    delta = getattr(ev, "delta", None)
                    if delta is None:
                        continue
                    if type(delta).__name__ == "ThinkingPartDelta":
                        # 推理模型的内部思考不属于用户可见内容，不能通过 SSE 泄漏。
                        continue
                    text = ""
                    if isinstance(delta, str):
                        text = delta
                    else:
                        text = getattr(delta, "content_delta", "") or ""
                    if text:
                        collected.append(text)
                        yield {"type": "delta", "text": text}
                elif name == "FinalResultEvent":
                    # 文本已通过 delta 流出；这里只做标记
                    pass
    except asyncio.CancelledError:
        # 请求任务被 ASGI 取消时，退出生成器；不要再伪造 error/done 事件。
        logger.debug("stream agent cancelled")
        raise
    except Exception as exc:
        logger.warning("stream agent failed: %s", exc)
        yield {"type": "error", "message": AGENT_ERROR_MESSAGE}
        return

    if await is_cancelled():
        return
    yield {"type": "done", "answer": "".join(collected)}


async def merge_event_streams(primary, secondary):
    """并行消费两个异步生成器并合并输出（写引擎流式进度与 agent 事件交织）。

    primary 为主流：其输出原样转发；它输出 {"abort": True} 时转发该条后立即结束；
    它正常终止（StopAsyncIteration）时取消 secondary 后结束——此时丢弃同轮到达的
    secondary 事件，不重建任务（重建会在空队列上永久阻塞）。
    secondary 的输出在 primary 未终止期间原样转发。
    """
    _END = object()

    async def _next(agen):
        try:
            return await agen.__anext__()
        except StopAsyncIteration:
            return _END

    p_iter = primary.__aiter__()
    s_iter = secondary.__aiter__()
    p_task = asyncio.create_task(_next(p_iter))
    s_task = asyncio.create_task(_next(s_iter))
    try:
        while p_task is not None:
            done, _ = await asyncio.wait(
                {p_task, s_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if p_task in done:
                item = p_task.result()
                if item is _END:
                    s_task.cancel()
                    p_task = None
                    continue
                if item.get("abort"):
                    s_task.cancel()
                    p_task = None
                    yield item
                    break
                yield item
                p_task = asyncio.create_task(_next(p_iter))
            if s_task in done:
                item = s_task.result()
                if item is not _END:
                    yield item
                    s_task = asyncio.create_task(_next(s_iter))
    except asyncio.CancelledError:
        p_task.cancel()
        s_task.cancel()
        raise
    finally:
        await asyncio.gather(
            *[t for t in (p_task, s_task) if t is not None],
            return_exceptions=True,
        )


def _collect_trace(result) -> list[ReactStep]:
    """从 agent 的消息历史中还原 ReACT trace（thought/action/observation）。"""
    steps: list[ReactStep] = []
    try:
        history = result.all_messages()
    except Exception:
        return steps
    for msg in history:
        parts = getattr(msg, "parts", None)
        if parts is None:
            continue
        for part in parts:
            ptype = getattr(part, "part_kind", "") or getattr(part, "type", "")
            content = getattr(part, "content", None)
            if ptype == "tool-call":
                steps.append(ReactStep(
                    thought="",
                    action=f"{getattr(part, 'tool_name', '')}({str(getattr(part, 'args', ''))[:100]})",
                    observation="",
                ))
            elif ptype == "tool-return":
                if steps:
                    steps[-1].observation = str(content)[:300]
            elif ptype == "text" and content:
                steps.append(ReactStep(thought="", action="", observation=str(content)[:200]))
    return steps


# ─── 通用工具：把 dict 结果转成 markdown 文本（工具返回给 LLM 的格式） ──
def to_tool_text(data: Any, *, max_chars: int = 1500) -> str:
    """工具返回内容转文本，供 LLM 观察。"""
    if isinstance(data, str):
        return data[:max_chars]
    if isinstance(data, BaseModel):
        return json.dumps(data.model_dump(), ensure_ascii=False)[:max_chars]
    if isinstance(data, dict):
        return json.dumps(data, ensure_ascii=False)[:max_chars]
    return str(data)[:max_chars]
