"""Screenplay mode — scene extraction API."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from fastapi import APIRouter, Query
from shared.exceptions import BadRequest, NotFound

router = APIRouter(prefix="/novels/{novel_id}/scenes", tags=["scenes"])


@router.get("/{chapter_num}")
async def get_chapter_scenes(
    novel_id: str,
    chapter_num: int,
):
    """Get scenes for a single chapter.

    Priority: LLM-extracted scenes (DB) → rule-based fallback.
    """
    from src.db import chapter_fact_store, novel_store
    from src.services.scene_extractor import extract_scenes

    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    # Try LLM scenes first (stored in chapter_facts.scenes_json)
    # Need to find the chapter PK (id) from chapter_num
    from src.db import chapter_store
    chapter = await chapter_store.get_chapter_content(novel_id, chapter_num)
    if chapter:
        llm_scenes = await chapter_fact_store.get_chapter_scenes(
            novel_id, chapter["id"],
        )
        if llm_scenes is not None:
            return {
                "chapter": chapter_num,
                "scenes": llm_scenes,
                "scene_count": len(llm_scenes),
                "source": "llm",
                "verified_empty": len(llm_scenes) == 0,
            }

    # Fallback to rule-based extraction
    scenes = await extract_scenes(novel_id, chapter_num)
    return {
        "chapter": chapter_num,
        "scenes": scenes,
        "scene_count": len(scenes),
        "source": "rule",
    }


@router.get("")
async def get_scenes_range(
    novel_id: str,
    chapter_start: int = Query(...),
    chapter_end: int = Query(...),
):
    """Get scenes for a range of chapters."""
    from src.db import novel_store
    from src.services.scene_extractor import get_chapter_scenes

    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    result = await get_chapter_scenes(novel_id, chapter_start, chapter_end)

    # Flatten for response
    all_scenes = []
    for ch_num in sorted(result.keys()):
        all_scenes.extend(result[ch_num])

    return {
        "chapter_start": chapter_start,
        "chapter_end": chapter_end,
        "chapters": {str(k): v for k, v in result.items()},
        "total_scenes": len(all_scenes),
    }


@router.post("/{chapter_num}/extract")
async def extract_chapter_scenes(
    novel_id: str,
    chapter_num: int,
):
    """用 LLM 精修单章场景 —— **按需触发，会产生 LLM 费用**。

    2026-09-15 起分析主链路不再每章预抽场景。原因：它不是「世界观抽取」——
    ChapterFact 的十类字段由一次调用全部产出、服务六个工作台 tab；而场景是
    **另一次独立的 LLM 调用**，只服务两个展示型消费者（场景库页 / 「编辑世界」
    的地点详情），主链路不该为「用户可能永远不点开的页面」每章付费。

    本端点把那次调用变成用户的显式动作：默认走规则版（免费、即时，字段完全相同），
    想看更细的场景边界时再点。结果写入 ``chapter_facts.scenes_json``，此后
    GET 同章会返回 ``source="llm"``。
    """
    import json as _json
    from src.db import chapter_fact_store, chapter_store, novel_store
    from src.models.chapter_fact import ChapterFact
    from src.services.scene_extractor import extract_scenes_llm

    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise NotFound("小说不存在")

    chapter = await chapter_store.get_chapter_content(novel_id, chapter_num)
    if not chapter:
        raise NotFound(f"第 {chapter_num} 章不存在")

    chapter_pk = chapter.get("id")
    if not chapter_pk:
        raise BadRequest(f"第 {chapter_num} 章尚未分析，无事实数据可用")

    row = await chapter_fact_store.get_chapter_fact(novel_id, chapter_pk)
    if not row:
        raise BadRequest("该章尚未分析，请先同步记忆")

    fact_data = row.get("fact")
    if isinstance(fact_data, str):
        fact_data = _json.loads(fact_data)
    if not fact_data:
        raise BadRequest("该章的事实层为空，请先同步记忆")

    scenes = await extract_scenes_llm(
        novel_id, chapter_pk, chapter_num, chapter.get("content") or "",
        ChapterFact(**fact_data),
    )
    return {
        "chapter": chapter_num,
        "scenes": scenes,
        "scene_count": len(scenes),
        "source": "llm",
        "verified_empty": len(scenes) == 0,
    }
