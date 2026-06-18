"""prediction 子路由共享的工具函数。避免 graph/prediction/character/reports 重复定义。"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

from app.models.chapter import Chapter
from app.services.prediction_service import WorldSnapshot, _world_state_to_snapshot


def chapters_to_content(chapters: list[Chapter]) -> list[dict]:
    """将 Chapter ORM 列表转为纯文本 dict 列表。"""
    result = []
    for ch in chapters:
        content = ch.novel_content or ""
        content = re.sub(r"<[^>]+>", "", content).strip()
        if not content:
            continue
        result.append({
            "chapter_index": ch.chapter_number - 1,
            "title": ch.title or f"第{ch.chapter_number}章",
            "content": content,
        })
    return result


def require_content(content: list[dict], msg: str = "没有章节内容") -> None:
    if not content:
        from app.exceptions import BadRequest
        raise BadRequest(msg)


async def resolve_world_snapshot(story_id: int) -> WorldSnapshot:
    """获取世界状态：必须依赖知识图谱，不可用时直接报错。"""
    from app.services.novel_graph_service import get_graphiti, get_story_world_state
    from app.exceptions import BadRequest

    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("知识图谱服务不可用，请先确认 Neo4j 已启动并构建知识图谱")

    world_state = await get_story_world_state(story_id)
    if not world_state.get("characters"):
        raise BadRequest("知识图谱暂无数据，请先点击「构建图谱」按钮")

    return _world_state_to_snapshot(world_state)
