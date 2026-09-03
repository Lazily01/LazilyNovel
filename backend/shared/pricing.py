"""LLM 定价表（每 1M token 美元价）——主应用与分析引擎共享。

来源：各厂商公开价目（2026-08 快照），新模型在此补一行即可。
成本只是估算（用户自配端点时真实价由端点决定），用于成本可视化与预算提示，
不做精确计费。
"""
from __future__ import annotations

# (input_per_1m_usd, output_per_1m_usd)
_PRICING: dict[str, tuple[float, float]] = {
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "MiniMax-M2.7": (0.14, 1.10),
    "MiniMax-M2.5": (0.14, 1.10),
    "qwen-plus": (0.28, 0.83),
    "moonshot-v1-auto": (0.69, 0.69),
    "glm-4-flash": (0.0, 0.0),
}

_DEFAULT_PRICING = (0.50, 1.50)  # 保守兜底

USD_TO_CNY = 7.2


def get_pricing(model: str) -> tuple[float, float]:
    """Get (input_per_1m_usd, output_per_1m_usd) for a model."""
    if model in _PRICING:
        return _PRICING[model]
    # 前缀匹配（如 "deepseek-chat-v2" → deepseek 系）
    prefix = model.split("-")[0]
    for key, pricing in _PRICING.items():
        if key.startswith(prefix):
            return pricing
    return _DEFAULT_PRICING


def estimate_cost_cny_cents(model: str, prompt_tokens: int, completion_tokens: int) -> int:
    """估算一次调用的成本（人民币分，四舍五入到分）。"""
    in_usd, out_usd = get_pricing(model)
    usd = (prompt_tokens * in_usd + completion_tokens * out_usd) / 1_000_000
    return max(0, round(usd * USD_TO_CNY * 100))
