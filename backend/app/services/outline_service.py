"""
大纲服务。
- 保存/读取大纲（复用 Story.plots 字段）
- 大纲自动生成
"""
from __future__ import annotations

import json
from typing import Any

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.prompts import OUTLINE_GENERATE_PROMPT
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.outline_service")

# 大纲节点 schema
OutlineNode = dict[str, Any]  # {"id": "n1", "text": "...", "order": 0, "parentId": "n0" | null}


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
        try:  # M6：正则提取后仍可能畸形，二次解析需捕获
            nodes = json.loads(match.group(0))
        except json.JSONDecodeError:
            raise UpstreamError("大纲生成返回的不是有效 JSON 数组")

    if not isinstance(nodes, list):
        raise UpstreamError("大纲生成结果必须是数组")

    return nodes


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
