"""服务商特有行为的收口点（quirks）。

历史做法：在各客户端里用 `if "deepseek" in base_url`、`if "volces.com" ...`
这类字符串猜测处理服务商差异，散落且漂移。现统一到这里：
- 端点 capabilities 数据（llm_endpoints.capabilities）优先；
- 未探测时按 base_url 猜测兜底（仅保留已验证的猜测）。
"""
from __future__ import annotations


def provider_quirks(base_url: str) -> dict:
    """按 base_url 猜测服务商特有行为。只放经过实测验证的条目。

    关于 `disable_thinking`（语义已收紧，2026-09-19）：
      True  = 可以/应当显式关闭思考（可安全发 thinking={"type":"disabled"}）
      False = **该模型不能关思考**，任何 thinking 控制参数都会吃 400，必须省略该参数
      None  = 未探测 → 消费方按历史行为处理（照发）
    """
    url = (base_url or "").lower()
    return {
        # DeepSeek 官方端点单次输出上限 8192
        "max_output_tokens": 8192 if "deepseek" in url else None,
        # 火山方舟：保留 host 级默认，精确结论走 capabilities（数据优先）。
        # 为什么保留（2026-09-19 对抗性审查发现）：这里改成 None 会**静默改掉另一条栈**——
        # analysis_engine/src/infra/openai_client.py:265/353 是**真值消费**
        # `if self._quirk("disable_thinking"):`，None 恒为假 → doubao 恢复「先想后答」变慢。
        # 而主 app 侧的 _thinking_controllable 是 `is not False`，端点 capabilities 里有
        # disable_thinking=false 时会覆盖这里的 True（glm-5.3-flash 已由 /probe 写入）。
        # 所以：host 默认保留（对未探测端点维持历史行为），精确事实交给 capabilities。
        "disable_thinking": "volces.com" in url,
        # 部分厂商对 response_format 兼容差（挂起/报错），应跳过该参数
        "json_response_format": not any(
            blocked in url for blocked in ("bigmodel.cn", "lingyiwanwu.com")
        ),
    }


def resolve_quirk(capabilities: dict | None, base_url: str, key: str):
    """解析一个 quirk：capabilities 数据优先，未配置回退 base_url 猜测。"""
    if capabilities and key in capabilities and capabilities[key] is not None:
        return capabilities[key]
    return provider_quirks(base_url).get(key)
