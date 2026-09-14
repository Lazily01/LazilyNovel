"""主应用与分析引擎共用的 LLM 常量（单一真相源）。

背景：Anthropic 原生协议等严格网关会硬校验 max_tokens ≤ 模型输出上限，
超限直接 400。调用侧按「最大需求」请求大值，发出前必须统一钳制。
"""
from __future__ import annotations

# 各模型「单次最大输出 tokens」（输出+思考共享）的全局兜底上限。
# 端点级可在 llm_endpoints.max_output_tokens 按模型单独配置，未配置时用此值。
DEFAULT_MAX_OUTPUT_TOKENS_CAP = 131072

# 长文写作类调用（写章/大纲/全书规划等）的期望输出上限：按最大需求请求，
# 实际发出前受端点输出上限钳制。
LONG_FORM_MAX_TOKENS = 262144
