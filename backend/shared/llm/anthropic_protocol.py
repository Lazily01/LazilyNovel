"""Anthropic Messages 协议层（主应用与分析引擎共用）。

此前协议转换/URL 拼接/请求头在主应用 text_model.py 和分析引擎
anthropic_client.py 各写一份，已经漂移过（max_tokens bug 两边各爆一次）。
这里只放纯函数，不发请求——传输层仍归各自的客户端。
"""
from __future__ import annotations

ANTHROPIC_VERSION = "2023-06-01"
# max_tokens 缺失时的兜底默认（低于任何端点钳制上限，安全）
DEFAULT_MAX_TOKENS = 16384


def messages_url(base_url: str) -> str:
    """Anthropic Messages API 端点。

    用户可能填 https://api.anthropic.com 或 https://api.anthropic.com/v1，
    统一规整为 {base}/v1/messages。
    """
    base = base_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return f"{base}/v1/messages"


def headers(api_key: str) -> dict[str, str]:
    return {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "Content-Type": "application/json",
    }


def openai_payload_to_anthropic(payload: dict) -> dict:
    """把 OpenAI 风格 payload 转换为 Anthropic Messages API 格式。

    - system 角色消息提取到顶层 system 参数（Anthropic 不允许 messages 里出现 system）
    - max_tokens 是 Anthropic 必填参数，缺失时给默认值
    - 保留 thinking 参数：部分网关（如火山 coding 网关的 deepseek-v4-pro）
      默认开启 extended thinking，必须显式声明意图（disable 或 enable+budget）。
      thinking 值由调用侧按用户设置注入。
    """
    messages = payload.get("messages", [])
    system_parts: list[str] = []
    chat_messages: list[dict] = []
    for msg in messages:
        if msg.get("role") == "system":
            system_parts.append(str(msg.get("content", "")))
        else:
            chat_messages.append({"role": msg["role"], "content": msg.get("content", "")})

    result: dict = {
        "model": payload["model"],
        "messages": chat_messages,
        "max_tokens": payload.get("max_tokens") or DEFAULT_MAX_TOKENS,
    }
    if payload.get("thinking"):
        result["thinking"] = payload["thinking"]
    if system_parts:
        result["system"] = "\n\n".join(system_parts)
    return result
