"""伏笔数据端点。"""

from fastapi import APIRouter, HTTPException

from src.db import novel_store
from src.services.foreshadowing_service import get_foreshadowing_list

router = APIRouter(prefix="/novels/{novel_id}/foreshadowing", tags=["foreshadowing"])


@router.get("")
async def get_foreshadowing(novel_id: str):
    """返回全书伏笔列表（待回收在前）。"""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    items = await get_foreshadowing_list(novel_id)
    return {"foreshadowing": items, "total": len(items)}
