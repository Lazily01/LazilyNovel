"""
文本模型客户端：调用任意 OpenAI 兼容的 /chat/completions 端点。

设计：
- TextModelConfig 只记录 (base_url, model, api_key, display_name)
  —— 不关心是 deepseek 还是 qwen，只要兼容 OpenAI 协议即可
- 端点配置由 deps 层从 llm_endpoints 表读出激活的那条
- 每次请求一个独立 httpx.AsyncClient（多人并发不共享连接池）
"""
from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import asyncio

import httpx

from app.core.logging import get_logger
from app.exceptions import BadRequest, MissingApiKey, UpstreamError
from app.services.prompts import (
    AI_ASSIST_PROMPTS,
    INLINE_COMPLETE_SYSTEM_PROMPT,
    NOVEL_SYSTEM_PROMPT,
    scene_split_prompt,
)

logger = get_logger("services.text_model")


# ─── 配置数据类 ────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class TextModelConfig:
    """一次调用所需的全部参数。

    base_url 会在构造时被规整：去重 trailing slash。
    """

    base_url: str
    model: str
    api_key: str
    display_name: str = ""

    def __post_init__(self) -> None:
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
) -> TextModelConfig:
    """构造文本模型配置，做一次性的清洗 + URL 安全校验。"""
    url = (base_url or "").strip().rstrip("/")
    m = (model or "").strip()
    key = (api_key or "").strip()

    if not url:
        raise BadRequest("Base URL 不能为空")
    if not _is_allowed_base_url(url):
        raise BadRequest("Base URL 仅支持 https，或本机 http 地址")
    if not m:
        raise BadRequest("Model 不能为空")
    if not key:
        raise MissingApiKey(display_name or "文本模型")

    return TextModelConfig(base_url=url, model=m, api_key=key, display_name=display_name or "文本模型")


def _auth_headers(cfg: TextModelConfig) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }


# ─── JSON 容错解析 ────────────────────────────────────
def _loads_json_lenient(text: str) -> Any:
    return json.loads(text, strict=False)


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
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
        if raw.endswith("```"):
            raw = raw[:-3]
        raw = raw.strip()
    try:
        return _loads_json_lenient(raw)
    except json.JSONDecodeError as first:
        match = re.search(r"\[[\s\S]*\]", raw)
        if not match:
            raise UpstreamError("Scene split response did not contain a JSON array") from first
        try:
            return _loads_json_lenient(match.group(0))
        except json.JSONDecodeError as second:
            raise UpstreamError("Scene split response was not valid JSON") from second


# ─── 流式重试 ────────────────────────────────────────
_STREAM_RETRIES = 2
_STREAM_RETRY_DELAY = 2.0
_STREAM_IDLE_TIMEOUT = 60.0  # 连续无有效 token 的秒数


async def _stream_chat_completions(
    payload: dict,
    cfg: TextModelConfig,
    *,
    timeout: float = 600,
    _strip_reasoning_params: bool = False,
) -> AsyncGenerator[str, None]:
    """带重试和空闲超时的流式 /chat/completions 调用。

    心跳口径：只要上游还在持续吐 SSE 行（content 或 reasoning_content），
    就视为存活；推理模型（mimo / deepseek-r1 等）思考阶段没有 content 但
    会持续输出 reasoning_content，不应被误判为空闲超时。

    注意：reasoning_content 是模型内部思考过程，不可作为输出。
    推理模型如果只输出了 reasoning 而 content 为空，说明 max_tokens
    不够或模型异常，应静默结束（由上层处理空结果）。

    _strip_reasoning_params: 内部使用，当上游 API 不识别禁用推理的参数
    返回 400 时，自动去掉这些参数重试一次。
    """
    last_exc: Exception | None = None
    for attempt in range(1, _STREAM_RETRIES + 2):
        try:
            import time

            last_activity_time = time.monotonic()
            has_reasoning = False
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    f"{cfg.base_url}/chat/completions",
                    json=payload,
                    headers=_auth_headers(cfg),
                ) as resp:
                    # 上游返回 400：可能是禁用推理的参数不被识别，
                    # 去掉这些参数重试一次
                    if resp.status_code == 400 and not _strip_reasoning_params:
                        body = await resp.aread()
                        logger.warning(
                            "上游 %s 返回 400，尝试去掉禁用推理参数重试: %s",
                            cfg.display_name,
                            body.decode("utf-8", errors="replace")[:200],
                        )
                        stripped = {
                            k: v for k, v in payload.items()
                            if k not in ("thinking",)
                        }
                        async for delta in _stream_chat_completions(
                            stripped, cfg, timeout=timeout, _strip_reasoning_params=True,
                        ):
                            yield delta
                        return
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
                            return
                        try:
                            data = json.loads(data_str)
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
                            yield content
                            last_activity_time = now
            # 流正常结束（非重试循环退出）
            # 如果推理模型只有 reasoning 无 content，记录警告
            if has_reasoning:
                logger.warning(
                    "推理模型 %s 流结束但无 content 输出（仅 reasoning），"
                    "可能 max_tokens 不足或模型异常",
                    cfg.display_name,
                )
            return
        except httpx.RemoteProtocolError as exc:
            last_exc = exc
            logger.warning(
                "stream attempt %d/%d failed: %s",
                attempt,
                _STREAM_RETRIES + 1,
                exc,
            )
            if attempt <= _STREAM_RETRIES:
                await asyncio.sleep(_STREAM_RETRY_DELAY)
            continue
        except UpstreamError:
            raise
    raise UpstreamError(f"上游连接中断（已重试 {_STREAM_RETRIES} 次）: {last_exc}")


# ─── 非流式调用（大纲分析等短任务） ──────────────────
async def complete_chat(
    messages: list[dict],
    cfg: TextModelConfig,
    *,
    timeout: float = 180,
    max_tokens: int = 4096,
) -> str:
    """非流式 /chat/completions 调用，直接返回完整响应文本。

    用于大纲生成、偏离检测等不需要流式输出的短任务。
    非流式调用不受推理模型思考阶段问题的影响——
    API 会在思考完成后返回 content。
    """
    payload = {
        "model": cfg.model,
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
    }
    last_exc: Exception | None = None
    for attempt in range(1, _STREAM_RETRIES + 2):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{cfg.base_url}/chat/completions",
                    json=payload,
                    headers=_auth_headers(cfg),
                )
                resp.raise_for_status()
                data = resp.json()
                msg = data["choices"][0]["message"]
                return msg.get("content") or msg.get("reasoning_content") or ""
        except httpx.RemoteProtocolError as exc:
            last_exc = exc
            logger.warning(
                "complete_chat attempt %d/%d failed: %s",
                attempt,
                _STREAM_RETRIES + 1,
                exc,
            )
            if attempt <= _STREAM_RETRIES:
                await asyncio.sleep(_STREAM_RETRY_DELAY)
            continue
    raise UpstreamError(f"上游连接中断（已重试 {_STREAM_RETRIES} 次）: {last_exc}")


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
        "max_tokens": 16384,
    }
    async for token in _stream_chat_completions(payload, cfg, timeout=timeout):
        yield token


async def stream_with_system(
    messages: list[dict],
    cfg: TextModelConfig,
    *,
    system_prompt: str,
    timeout: float = 600,
    max_tokens: int | None = None,
    disable_reasoning: bool = False,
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
    if disable_reasoning:
        # 禁用推理模型的思考模式。
        # 实测 mimo-v2.5: thinking={type:disabled} 有效；enable_thinking=false 无效；reasoning_effort=none 报400
        # 不同推理模型 API 参数不同，只放经过验证的参数，避免触发上游 400 错误。
        payload["thinking"] = {"type": "disabled"}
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
        "max_tokens": 16384,
    }
    last_exc: Exception | None = None
    for attempt in range(1, _STREAM_RETRIES + 2):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{cfg.base_url}/chat/completions",
                    json=payload,
                    headers=_auth_headers(cfg),
                )
                resp.raise_for_status()
                data = resp.json()
                msg = data["choices"][0]["message"]
                return msg.get("content") or msg.get("reasoning_content") or ""
        except httpx.RemoteProtocolError as exc:
            last_exc = exc
            logger.warning("generate_novel attempt %d/%d failed: %s", attempt, _STREAM_RETRIES + 1, exc)
            if attempt <= _STREAM_RETRIES:
                await asyncio.sleep(_STREAM_RETRY_DELAY)
            continue
    raise UpstreamError(f"上游连接中断（已重试 {_STREAM_RETRIES} 次）: {last_exc}")


async def split_scenes(
    chat_messages: list[dict],
    cfg: TextModelConfig,
    *,
    character_profiles: str = "",
    page_count: int = 10,
    timeout: float = 120,
) -> list[str]:
    prompt = scene_split_prompt(page_count)
    if character_profiles:
        prompt += f"\n\n以下是角色外貌设定，分镜描述中必须严格匹配这些外貌特征：\n{character_profiles}"
    user_messages = chat_messages + [{"role": "user", "content": prompt}]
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
            }
        ]
        + user_messages,
        "stream": False,
    }
    last_exc: Exception | None = None
    for attempt in range(1, _STREAM_RETRIES + 2):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{cfg.base_url}/chat/completions",
                    json=payload,
                    headers=_auth_headers(cfg),
                )
                resp.raise_for_status()
                msg = resp.json()["choices"][0]["message"]
                raw = msg.get("content") or msg.get("reasoning_content") or ""

            scenes = _extract_json_array(raw)
            if not isinstance(scenes, list) or not all(isinstance(s, str) for s in scenes):
                raise UpstreamError("Scene split response must be a JSON array of strings")
            if len(scenes) != page_count:
                raise UpstreamError(f"Expected {page_count} scenes, got {len(scenes)}")
            return scenes
        except httpx.RemoteProtocolError as exc:
            last_exc = exc
            logger.warning("split_scenes attempt %d/%d failed: %s", attempt, _STREAM_RETRIES + 1, exc)
            if attempt <= _STREAM_RETRIES:
                await asyncio.sleep(_STREAM_RETRY_DELAY)
            continue
    raise UpstreamError(f"上游连接中断（已重试 {_STREAM_RETRIES} 次）: {last_exc}")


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
) -> AsyncGenerator[str, None]:
    if action not in AI_ASSIST_PROMPTS:
        raise BadRequest(f"Unknown action: {action}")
    if not text and action != "continue":
        raise BadRequest("text is required")
    if action == "continue" and not (text or context):
        raise BadRequest("text or context is required for continue")

    system_prompt = AI_ASSIST_PROMPTS[action]
    if action == "continue":
        user_content = f"已写好的正文：\n\n{text or context}\n\n请直接续写下一段："
    elif context:
        user_content = f"前文背景（仅供参考，不用改写它）：\n{context}\n\n需要处理的目标段落：\n{text}"
    else:
        user_content = text

    async for delta in stream_with_system(
        [{"role": "user", "content": user_content}],
        cfg,
        system_prompt=system_prompt,
        max_tokens=_AI_ASSIST_MAX_TOKENS.get(action, 800),
        disable_reasoning=True,
    ):
        yield delta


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
