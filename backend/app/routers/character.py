"""角色档案子路由：从图谱+LLM生成详细角色人设。

从 prediction.py 拆分出，只负责角色档案的丰富/批量生成。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.deps import get_owned_story
from app.models.story import Story

router = APIRouter(prefix="/api", tags=["characters"])


@router.post("/stories/{story_id}/enrich-character")
async def enrich_character_endpoint(
    request: Request,
    story: Story = Depends(get_owned_story),
):
    """角色档案二次丰富：图谱检索 + LLM 生成详细人设。"""
    body = await request.json()
    character_name = body.get("character_name", "")
    role_type = body.get("role_type", "")
    if not character_name:
        from app.exceptions import BadRequest
        raise BadRequest("character_name 不能为空")

    from app.services.character_profile import enrich_character_profile

    profile = await enrich_character_profile(story.id, character_name, role_type)
    return profile.to_dict()


@router.post("/stories/{story_id}/batch-enrich-characters")
async def batch_enrich_characters(
    request: Request,
    story: Story = Depends(get_owned_story),
):
    """批量并行生成角色档案（最多5个并行）。"""
    body = await request.json()
    characters = body.get("characters", [])
    if not characters:
        from app.exceptions import BadRequest
        raise BadRequest("characters 列表不能为空")

    from app.services.character_profile import batch_enrich_character_profiles

    profiles = await batch_enrich_character_profiles(story.id, characters)
    return {"profiles": [p.to_dict() for p in profiles]}
