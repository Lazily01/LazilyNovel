"""世界观页数据端点（列表/详情）。

地图链归档（2026-09-21，ADR-0002 执行）后由 world_data 轻量供数：
只产地点清单 + 地理上下文，不再产布局/地形/轨迹/坐标。响应形状与
前端 MapData 保持兼容（地图字段为空壳），地图视图已随链下线。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import APIRouter, Query
from shared.exceptions import NotFound

from src.db import novel_store
from src.services.visualization_service import get_world_data

router = APIRouter(prefix="/novels/{novel_id}/map", tags=["map"])


@router.get("")
async def get_map(
    novel_id: str,
    chapter_start: int | None = Query(None),
    chapter_end: int | None = Query(None),
):
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    return await get_world_data(novel_id, chapter_start or 0, chapter_end or 0)
