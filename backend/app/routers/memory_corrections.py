"""记忆勘误子路由：查看作品记忆事实、作者纠错、删除勘误。

勘误存储复用 analysis_engine 的 analyzer_entity_overrides 覆盖层
（override_type='fact_correction'），在 memory_facts 读取函数内应用，
对下游写作注入（conversation_tools 锚点）立即生效，无需重新分析。
"""
from __future__ import annotations
from typing import Literal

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
    scope: Literal["chapter", "story"] | None = None
    field: Literal["state", "profile", "emotion", "attitude", "foreshadowing"] = "state"
    chapter_id: int | None = Field(default=None, gt=0)
    target: str = Field(default="", max_length=200)
    operation: Literal["replace", "clear"] = "replace"
    author_note: str = Field(default="", max_length=2000)
    expected_source_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    supersedes_id: int | None = Field(default=None, gt=0)


@router.get("/stories/{story_id}/memory-facts")
async def list_memory_facts(story: Story = Depends(get_owned_story), chapter: int | None = None):
    """列出作品记忆事实（角色 / 伏笔），已应用勘误，带 corrected 标记。"""
    from app.exceptions import BadRequest
    if chapter is not None and chapter <= 0:
        raise BadRequest("章节号必须大于零")
    world = await memory_facts.get_story_world_state(story.id, **({"chapter_end": chapter} if chapter is not None else {}))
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
    if not payload.corrected_text.strip() and payload.operation != "clear":
        from app.exceptions import BadRequest
        raise BadRequest("勘误内容不能为空")
    try:
        if payload.scope is not None:
            return await memory_facts.save_fact_correction(
                story.id, payload.kind, payload.key, payload.corrected_text,
                scope=payload.scope, field=payload.field, chapter_id=payload.chapter_id,
                target=payload.target, operation=payload.operation, author_note=payload.author_note,
                expected_source_digest=payload.expected_source_digest, supersedes_id=payload.supersedes_id,
            )
        if payload.operation != "replace" or payload.field != "state" or payload.chapter_id is not None or payload.target:
            raise ValueError("请选择本章纠正或永久设定")
        return await memory_facts.save_fact_correction(
            story.id, payload.kind, payload.key, payload.corrected_text
        )
    except ValueError as exc:
        from app.exceptions import BadRequest
        raise BadRequest(str(exc))


@router.delete("/stories/{story_id}/memory-corrections/{override_id}")
async def delete_correction(override_id: int, story: Story = Depends(get_owned_story)):
    """删除一条勘误（恢复自动抽取的事实）。"""
    from app.exceptions import BadRequest
    try:
        ok = await memory_facts.delete_fact_correction(story.id, override_id)
    except ValueError as error:
        raise BadRequest(str(error)) from error
    return {"ok": ok}


class MemoryUpgradeIn(BaseModel):
    chapter_ids: list[int] | None = None


@router.get("/stories/{story_id}/memory-upgrade")
async def memory_upgrade_plan(story: Story = Depends(get_owned_story)):
    from app.services.memory_upgrade import upgrade_plan
    return await upgrade_plan(story.id)


@router.post("/stories/{story_id}/memory-upgrade")
async def begin_memory_upgrade(payload: MemoryUpgradeIn, story: Story = Depends(get_owned_story)):
    from app.services.memory_upgrade import start_upgrade
    from app.exceptions import BadRequest
    try:
        return await start_upgrade(story.id, payload.chapter_ids)
    except ValueError as error:
        raise BadRequest(str(error)) from error


@router.get("/stories/{story_id}/memory-revisions")
async def memory_revisions(chapter: int, story: Story = Depends(get_owned_story)):
    from src.db.fact_revision_store import list_revisions
    from app.exceptions import BadRequest
    if chapter <= 0:
        raise BadRequest("请选择正文章节")
    return {"revisions": await list_revisions(str(story.id), chapter)}


@router.get("/stories/{story_id}/memory-revisions/{revision_id}")
async def memory_revision(revision_id: int, story: Story = Depends(get_owned_story)):
    from src.db.fact_revision_store import get_revision
    from app.exceptions import NotFound
    result = await get_revision(str(story.id), revision_id)
    if result is None:
        raise NotFound("历史记忆不存在")
    return result


@router.post("/stories/{story_id}/memory-revisions/{revision_id}/restore")
async def restore_memory_revision(revision_id: int, story: Story = Depends(get_owned_story)):
    from app.services.memory_upgrade import restore_revision
    from app.exceptions import BadRequest
    try:
        return await restore_revision(story.id, revision_id)
    except ValueError as error:
        raise BadRequest(str(error)) from error
