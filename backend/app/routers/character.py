"""角色档案子路由：从图谱+LLM生成详细角色人设。

从 prediction.py 拆分出，只负责角色档案的丰富/批量生成。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import get_current_user, get_owned_story
from app.models.story import Story
from app.schemas.graph import CharacterBatchEnrichIn, CharacterEnrichIn

router = APIRouter(prefix="/api", tags=["characters"], dependencies=[Depends(get_current_user)])


@router.post("/stories/{story_id}/enrich-character")
async def enrich_character_endpoint(
    payload: CharacterEnrichIn,
    story: Story = Depends(get_owned_story),
):
    """角色档案二次丰富：图谱检索 + LLM 生成详细人设。"""
    from app.services.character_profile import enrich_character_profile

    profile = await enrich_character_profile(story.id, payload.character_name, payload.role_type)
    return profile.to_dict()


@router.post("/stories/{story_id}/batch-enrich-characters")
async def batch_enrich_characters(
    payload: CharacterBatchEnrichIn,
    story: Story = Depends(get_owned_story),
):
    """批量并行生成角色档案（最多5个并行）。"""
    from app.services.character_profile import batch_enrich_character_profiles

    profiles = await batch_enrich_character_profiles(story.id, payload.characters)
    return {"profiles": [p.to_dict() for p in profiles]}
