"""记忆勘误子路由：查看作品记忆事实、作者纠错、删除勘误。

勘误存储复用 analysis_engine 的 analyzer_entity_overrides 覆盖层
（override_type='fact_correction'），在 memory_facts 读取函数内应用，
对下游写作注入（conversation_tools 锚点）立即生效，无需重新分析。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.deps import get_owned_story
from shared.models.story import Story
from app.services import memory_facts

router = APIRouter(prefix="/api", tags=["memory-corrections"], dependencies=[Depends(get_owned_story)])


class CorrectionIn(BaseModel):
    kind: str = Field(..., description="character | foreshadowing")
    key: str = Field(..., description="角色名（character）或伏笔 uuid（foreshadowing）")
    corrected_text: str = Field(..., max_length=2000)


@router.get("/stories/{story_id}/memory-facts")
async def list_memory_facts(story: Story = Depends(get_owned_story)):
    """列出作品记忆事实（角色 / 伏笔），已应用勘误，带 corrected 标记。"""
    world = await memory_facts.get_story_world_state(story.id)
    corrections = await memory_facts.list_fact_corrections(story.id)
    return {
        "characters": [
            {
                "name": c.get("name", ""),
                "summary": c.get("summary", ""),
                "corrected": bool(c.get("corrected")),
                "correction_id": c.get("correction_id"),
            }
            for c in (world.get("characters") or [])
        ],
        "foreshadowing": [
            {
                "uuid": f.get("uuid", ""),
                "name": f.get("name", ""),
                "summary": f.get("summary", ""),
                "status": f.get("latest_status", ""),
                "corrected": bool(f.get("corrected")),
                "correction_id": f.get("correction_id"),
            }
            for f in (world.get("foreshadowing") or [])
        ],
        "corrections": corrections,
    }


@router.put("/stories/{story_id}/memory-corrections")
async def save_correction(payload: CorrectionIn, story: Story = Depends(get_owned_story)):
    """新增/更新一条勘误（同 key upsert），立即影响后续写作注入。"""
    if not payload.corrected_text.strip():
        from app.exceptions import BadRequest
        raise BadRequest("勘误内容不能为空")
    try:
        return await memory_facts.save_fact_correction(
            story.id, payload.kind, payload.key, payload.corrected_text
        )
    except ValueError as exc:
        from app.exceptions import BadRequest
        raise BadRequest(str(exc))


@router.delete("/stories/{story_id}/memory-corrections/{override_id}")
async def delete_correction(override_id: int, story: Story = Depends(get_owned_story)):
    """删除一条勘误（恢复自动抽取的事实）。"""
    ok = await memory_facts.delete_fact_correction(story.id, override_id)
    return {"ok": ok}
