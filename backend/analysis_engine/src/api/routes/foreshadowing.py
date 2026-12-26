"""伏笔数据端点。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import APIRouter, Query
from shared.exceptions import NotFound

from src.db import novel_store
from src.services.foreshadowing_service import get_foreshadowing_list

router = APIRouter(prefix="/novels/{novel_id}/foreshadowing", tags=["foreshadowing"])


@router.get("")
async def get_foreshadowing(
    novel_id: str,
    chapter_start: int | None = Query(None, description="只看埋设/回收章节在该章及之后的伏笔"),
    chapter_end: int | None = Query(None, description="只看埋设/回收章节在该章及之前的伏笔"),
    include_trail: bool = False,
):
    """返回全书伏笔列表（待回收在前），可按章节范围筛选。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    # 第 0 章是蓝图规划，不是正文已埋下的伏笔；规划供写作上下文另行读取。
    items = await get_foreshadowing_list(novel_id, include_planned=False, **({"include_trail": True} if include_trail else {}))

    # 章节范围过滤：埋设(first_chapter)或回收(last_chapter)任一落在范围内即保留
    if chapter_start is not None:
        items = [
            it for it in items
            if it.get("first_chapter", 0) >= chapter_start or it.get("last_chapter", 0) >= chapter_start
        ]
    if chapter_end is not None:
        items = [
            it for it in items
            if it.get("first_chapter", 0) <= chapter_end or it.get("last_chapter", 0) <= chapter_end
        ]

    return {"foreshadowing": items, "total": len(items)}
