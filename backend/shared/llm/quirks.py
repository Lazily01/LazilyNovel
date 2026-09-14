"""服务商特有行为的收口点（quirks）。

历史做法：在各客户端里用 `if "deepseek" in base_url`、`if "volces.com" ...`
这类字符串猜测处理服务商差异，散落且漂移。现统一到这里：
- 端点 capabilities 数据（llm_endpoints.capabilities）优先；
- 未探测时按 base_url 猜测兜底（仅保留已验证的猜测）。
"""
from __future__ import annotations


def provider_quirks(base_url: str) -> dict:
    """按 base_url 猜测服务商特有行为。只放经过实测验证的条目。"""
    url = (base_url or "").lower()
    return {
        # DeepSeek 官方端点单次输出上限 8192
        "max_output_tokens": 8192 if "deepseek" in url else None,
        # 火山方舟 doubao seed 系列默认深度思考，先想后答极慢，应显式关闭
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
