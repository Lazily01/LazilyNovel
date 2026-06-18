"""
大纲偏离检测服务。
- 保存/读取大纲（复用 Story.plots 字段）
- 调用 LLM 检测章节内容与大纲的偏离程度
- 支持大纲自动生成
"""
from __future__ import annotations

import json
from typing import Any

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.prompts import OUTLINE_DEVIATION_SYSTEM_PROMPT, OUTLINE_GENERATE_PROMPT
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.outline_service")

# 大纲节点 schema
OutlineNode = dict[str, Any]  # {"id": "n1", "text": "...", "order": 0, "parentId": "n0" | null}
DeviationResult = dict[str, Any]  # {"score": 85, "status": "on_track", ...}


def parse_outline(raw: str | list | None) -> list[OutlineNode]:
    """将 `plots` 字段的原始值解析为大纲节点列表。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
        return []
    except (json.JSONDecodeError, TypeError):
        return []


def serialize_outline(nodes: list[OutlineNode]) -> str:
    """将大纲节点列表序列化为 JSON 字符串，存入 plots 字段。"""
    return json.dumps(nodes, ensure_ascii=False)


def _build_deviation_payload(outline: list[OutlineNode], chapter_content: str) -> dict:
    """构建偏离检测的 LLM 请求 payload。"""
    outline_text = "\n".join(
        f"{node.get('order', i) + 1}. {node.get('text', '')}"
        for i, node in enumerate(outline)
    )
    user_content = (
        f"【故事大纲】\n{outline_text}\n\n"
        f"【当前章节内容】\n{chapter_content[:4000]}\n\n"
        "请分析以上章节内容与大纲的偏离程度，输出 JSON。"
    )
    return {
        "model": "",  # 由调用方填入
        "messages": [
            {"role": "system", "content": OUTLINE_DEVIATION_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "stream": False,  # 同步调用，分析内容短
    }


def _build_generate_payload(story_info: str) -> dict:
    """构建大纲自动生成的 LLM 请求 payload。"""
    return {
        "model": "",  # 由调用方填入
        "messages": [
            {"role": "system", "content": OUTLINE_GENERATE_PROMPT},
            {
                "role": "user",
                "content": f"请为以下故事生成大纲：\n{story_info}",
            },
        ],
        "stream": False,
    }


def _parse_deviation_json(raw: str) -> DeviationResult:
    """从 LLM 原始输出中提取偏离检测的 JSON 结果。"""
    raw = raw.strip()
    # 去除可能的 markdown 代码块包裹
    if raw.startswith("```"):
        lines = raw.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        # 尝试用正则提取 JSON 对象
        import re
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            raise UpstreamError("大纲偏离检测返回的不是有效 JSON")
        result = json.loads(match.group(0))

    # 校验必要字段
    score = result.get("score", 50)
    if not isinstance(score, (int, float)):
        score = 50
    score = max(0, min(100, int(score)))

    status = result.get("status", "slight_deviation")
    if status not in ("on_track", "slight_deviation", "major_deviation"):
        status = "slight_deviation"

    return {
        "score": score,
        "status": status,
        "summary": str(result.get("summary", "")),
        "affected_outline_points": result.get("affected_outline_points", []),
        "suggestion": str(result.get("suggestion", "")),
    }


def _parse_generate_json(raw: str) -> list[OutlineNode]:
    """从 LLM 原始输出中提取大纲生成结果。"""
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    try:
        nodes = json.loads(raw)
    except json.JSONDecodeError:
        import re
        match = re.search(r"\[[\s\S]*\]", raw)
        if not match:
            raise UpstreamError("大纲生成返回的不是有效 JSON 数组")
        nodes = json.loads(match.group(0))

    if not isinstance(nodes, list):
        raise UpstreamError("大纲生成结果必须是数组")

    return nodes


async def detect_deviation(
    outline: list[OutlineNode],
    chapter_content: str,
    cfg: TextModelConfig,
) -> DeviationResult:
    """检测章节内容与大纲的偏离程度（同步调用）。"""
    if not outline:
        raise BadRequest("尚未设置大纲，请先导入大纲")
    if not chapter_content.strip():
        raise BadRequest("章节内容为空，无法检测偏离")

    payload = _build_deviation_payload(outline, chapter_content)
    payload["model"] = cfg.model

    raw = await complete_chat(
        payload["messages"],
        cfg,
        timeout=120,
        max_tokens=4096,
    )

    if not raw:
        raise UpstreamError("大纲偏离检测返回空内容，请稍后重试")

    return _parse_deviation_json(raw)


async def generate_outline(
    story_info: str,
    cfg: TextModelConfig,
) -> list[OutlineNode]:
    """根据故事信息自动生成大纲。"""
    if not story_info.strip():
        raise BadRequest("故事信息为空，无法生成大纲")

    payload = _build_generate_payload(story_info)
    payload["model"] = cfg.model

    raw = await complete_chat(
        payload["messages"],
        cfg,
        timeout=180,
        max_tokens=8192,
    )

    if not raw:
        raise UpstreamError("大纲生成返回空内容，请稍后重试")

    return _parse_generate_json(raw)
