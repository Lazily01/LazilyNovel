"""LLM 错误分类学（主应用与分析引擎共用的单一真相源）。

背景：上游 400 有一族完全不同的病因——敏感词拦截（重试无用）、参数非法
（重试无用，应换模型/改配置）、thinking 参数不被识别（剥参重试有效）、
限流（退避重试有效）。此前全部塞进一个字符串 UpstreamError，导致：
- 网关 SensitiveContentDetected 被误判为「不支持 thinking」白白重试；
- 用户看到的错误是无法执行的原始 JSON。
本模块把「上游响应」翻译成带用户可执行建议的类型，调用方按类型决定重试与展示。
"""
from __future__ import annotations

import json


class LLMUpstreamFailure(Exception):
    """上游返回的失败（带分类与用户可读消息）。子类决定重试策略。"""

    # 用户可读的一句话病因（中文，可执行）
    user_message: str = "上游服务返回错误"

    def __init__(self, detail: str = "", *, user_message: str | None = None):
        self.detail = detail
        if user_message:
            self.user_message = user_message
        super().__init__(detail or self.user_message)

    def __str__(self) -> str:
        return self.user_message


class LLMContentBlocked(LLMUpstreamFailure):
    """内容审核拦截（敏感词等）。重试无效，用户需调整内容或换模型。"""

    user_message = "上游内容审核拦截了本次请求（重试无效）：请调整故事设定/措辞，或换一个模型端点"


class LLMInvalidParams(LLMUpstreamFailure):
    """参数非法（max_tokens 超限、未知参数等）。重试无效，属于配置/代码问题。"""

    user_message = "请求参数被上游拒绝（重试无效）：请检查端点配置（模型名/最大输出 tokens），或反馈给开发者"


class LLMAuthError(LLMUpstreamFailure):
    """鉴权失败（401/403）。检查 API Key。"""

    user_message = "上游鉴权失败：请检查端点的 API Key 是否正确/有效"


class LLMQuotaError(LLMUpstreamFailure):
    """欠费/额度耗尽。需要充值或换端点。"""

    user_message = "上游账户额度不足：请充值或切换到其它模型端点"


class LLMRateLimited(LLMUpstreamFailure):
    """限流（429）。退避重试有效。"""

    user_message = "上游限流中，请稍后重试"


class LLMServerError(LLMUpstreamFailure):
    """上游 5xx。退避重试有效。"""

    user_message = "上游服务暂时不可用，请稍后重试"


def _body_field(body_text: str, *keys: str) -> str:
    """从上游错误体里尽力抠出 code/message（各网关格式不一，失败返回空串）。"""
    try:
        data = json.loads(body_text)
    except (json.JSONDecodeError, TypeError):
        return ""
    # 兼容 {"error": {"code": ..}} / {"error": "str"} / {"code": ..} 等常见形状
    for _ in range(3):
        if isinstance(data, dict) and isinstance(data.get("error"), (dict, str)):
            data = data["error"]
        else:
            break
    if isinstance(data, dict):
        for k in keys:
            v = data.get(k)
            if isinstance(v, str) and v:
                return v
    if isinstance(data, str):
        return data
    return ""


def extract_error_reason(body_text: str, limit: int = 200) -> str:
    """从上游错误体里抠出「上游自述的原因」——对外报错用这个，不回显原始响应体。

    为什么不能直接回显响应体：端点的 base_url 由用户填写，可以是任意地址。
    把原始响应体塞进 API 错误信息，等于给 SSRF 探测开了一条读取通道——把
    base_url 指向内网服务，错误信息里就带回了内网返回的 HTML/纯文本/元数据。
    真实上游网关（OpenAI/DeepSeek/各类中转）的报错原因都在 JSON 的
    message/code/detail 字段里，取这个足够定位问题；取不到就返回空串，
    由调用方只报状态码。诊断所需的完整响应体请写服务端日志。
    """
    return _body_field(body_text, "message", "detail", "msg", "code")[:limit]


def classify_upstream_failure(status: int, body_text: str) -> LLMUpstreamFailure:
    """把「HTTP 状态 + 响应体」翻译成分类错误。供两个客户端栈在非重试路径调用。"""
    code = _body_field(body_text, "code")
    message = _body_field(body_text, "message")
    haystack = f"{code} {message}"

    if "SensitiveContentDetected" in haystack or "content_filter" in haystack.lower():
        return LLMContentBlocked(detail=f"HTTP {status}: {body_text[:300]}")
    if status == 401 or status == 403:
        return LLMAuthError(detail=f"HTTP {status}: {body_text[:300]}")
    _quota_signals = ("insufficient", "quota", "arrears", "欠费", "余额不足", "额度不足")
    if any(s in haystack.lower() or s in haystack for s in _quota_signals):
        return LLMQuotaError(detail=f"HTTP {status}: {body_text[:300]}")
    if status == 400 and ("InvalidParameter" in haystack or "max_tokens" in haystack
                          or "not valid" in haystack):
        return LLMInvalidParams(detail=f"HTTP {status}: {body_text[:300]}")
    if status == 429:
        return LLMRateLimited(detail=f"HTTP {status}: {body_text[:300]}")
    if status >= 500:
        return LLMServerError(detail=f"HTTP {status}: {body_text[:300]}")

    # 兜底：保留原始信息（上层决定是否透出）
    return LLMUpstreamFailure(detail=f"HTTP {status}: {body_text[:300]}")


def is_thinking_param_rejection(body_text: str) -> bool:
    """判断 400 响应体是否在抱怨 thinking/未知参数——只有这类才值得剥参重试。"""
    haystack = _body_field(body_text, "code") + " " + _body_field(body_text, "message")
    if not haystack.strip():
        haystack = body_text[:500]
    lowered = haystack.lower()
    signals = (
        "thinking",                      # 显式提到 thinking / thinking_budget / enable_thinking
        "reasoning_effort",              # OpenAI 兼容推理档位
        "reasoning",                     # reasoning 参数不被识别
        "extra_forbidden",               # OpenAI 系：unknown param
        "unexpected keyword",            # 另一种未知参数措辞
        "unrecognized request argument",  # OpenAI 经典措辞
        "unknown parameter",
    )
    return any(s in lowered for s in signals)
