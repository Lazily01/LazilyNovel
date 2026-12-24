"""文风约束提取服务 — 从参考文本中提取结构化文风配方。"""
from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.services.text_model import EmptyModelResponse, TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

logger = get_logger("services.style")

_EXTRACT_PROMPT = """你是一位文学评论家，请分析以下小说片段的写作风格，输出结构化的「文风配方」。

【小说片段】
{text}

【任务】
严格按 JSON 格式输出（不要 markdown 代码块、不要额外说明），字段如下：
{{
  "tone": "整体语调（如：冷峻克制 / 轻松幽默 / 抒情诗意 / 紧张悬疑）",
  "pacing": "叙事节奏（如：快节奏短句推进 / 慢节奏细腻铺陈 / 张弛交替）",
  "pov": "视角（如：第一人称限制 / 第三人称全知 / 多视角切换）",
  "dialogue_style": "对话风格（如：简短有力、口语化 / 文雅书面 / 大量内心独白）",
  "description_density": "描写密度（如：重环境渲染 / 重动作白描 / 均衡）",
  "sentence_rhythm": "句式节奏（如：长短句交替 / 短促有力 / 绵长复合句）",
  "taboos": ["该作者明显回避的写法（如：不用感叹号 / 不直接写血腥 / 少用形容词）"]
}}
"""


async def extract_style_constraint(text: str, cfg: TextModelConfig) -> dict[str, Any]:
    """从文本中提取结构化文风约束（同时保留原文样章片段做 few-shot）。"""
    sample_excerpt = (text or "").strip()[:1200]
    # 截断保护
    if len(text) > 12000:
        text = text[:12000]

    prompt = _EXTRACT_PROMPT.format(text=text)
    try:
        raw = await complete_chat(
            messages=[{"role": "user", "content": prompt}],
            cfg=cfg,
            max_tokens=1024,
            timeout=45,
        )
    except EmptyModelResponse:
        logger.warning("文风提取：模型返回空正文，返回空约束")
        return {}

    # 解析 JSON
    try:
        data = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        logger.warning("文风提取 JSON 解析失败: %s", exc)
        return {}
    if not isinstance(data, dict):
        data = {}
    # 形容词/配方对写作模型影响远小于原文范例：把作者贴的 300~1500 字原文
    # 直接带进约束，写章时作为 few-shot 注入（只学写法，不抄情节）。
    if sample_excerpt:
        data["sample_excerpt"] = sample_excerpt
    # 同步算出零 LLM 统计校准基线 + 零频套话避用清单（不阻塞提取主流程）。
    if (text or "").strip():
        try:
            from app.services.style_fingerprint import compute_style_calibration

            data["calibration"] = compute_style_calibration(text)
        except Exception as exc:  # noqa: BLE001
            logger.debug("文风校准基线计算跳过: %s", exc)
    return data


def format_style_for_prompt(constraint: dict[str, Any]) -> str:
    """把文风约束 JSON 转成注入 system prompt 的自然语言段落。"""
    if not constraint:
        return ""
    lines = ["【文风约束 — 请严格遵循以下风格要求】"]
    field_labels = {
        "tone": "语调",
        "pacing": "节奏",
        "pov": "视角",
        "dialogue_style": "对话风格",
        "description_density": "描写密度",
        "sentence_rhythm": "句式节奏",
    }
    for key, label in field_labels.items():
        val = constraint.get(key)
        if val:
            lines.append(f"- {label}：{val}")
    taboos = constraint.get("taboos")
    if taboos and isinstance(taboos, list):
        lines.append(f"- 禁忌：{'；'.join(str(t) for t in taboos)}")
    return "\n".join(lines)
