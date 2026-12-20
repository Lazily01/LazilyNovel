"""WorldStructure REST routes (all except /rebuild-hierarchy)."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from fastapi import APIRouter
from shared.exceptions import NotFound
from fastapi.responses import StreamingResponse

from src.db import novel_store, world_structure_store

from .helpers import _count_roots, _sse

logger = logging.getLogger("src.api.routes.world_structure")

router = APIRouter(prefix="/novels/{novel_id}/world-structure", tags=["world-structure"])


@router.get("")
async def get_world_structure(novel_id: str):
    """Return the WorldStructure for a novel."""
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    ws = await world_structure_store.load(novel_id)
    if ws is None:
        # 与原先 load_with_overrides 的兜底一致：没有结构时给默认结构
        from src.models.world_structure import WorldStructure

        ws = WorldStructure.create_default(novel_id)
    return ws.model_dump()
