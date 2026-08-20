"""文风样章端点：作者提供样章 → 提取文风配方+指纹 → 存入 story.style_constraint。"""
from __future__ import annotations

import json as _json
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.models.story import Story
from app.models.user import User
from app.services.style_fingerprint import extract_style_profile
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api/stories", tags=["style"], dependencies=[Depends(get_current_user)])


class StyleExtractIn(BaseModel):
    sample_text: str = Field(..., min_length=1, max_length=20000)

@router.get("/{story_id}/style")
async def get_story_style(story: Story = Depends(get_owned_story)):
    """返回作品当前文风约束（tone + style_profile），供顶栏「文风已锁定」查看详情。"""
    constraint: dict = {}
    if story.style_constraint:
        try:
            parsed = _json.loads(story.style_constraint)
            if isinstance(parsed, dict):
                constraint = parsed
        except Exception:
            constraint = {}
    return {"constraint": constraint}


@router.post("/{story_id}/style-extract")
async def extract_story_style(
    body: StyleExtractIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """从样章提取文风配方+指纹，并入 style_constraint 保存。

    style_constraint 最终结构：
    { ...原有字段（tone 等）, "style_profile": {"recipe": ..., "fingerprint": {...}} }
    """
    from app.exceptions import BadRequest

    sample = (body.sample_text or "").strip()
    if len(re.sub(r"\s+", "", sample)) < 50:
        raise BadRequest("样章太短，请至少粘贴 50 字正文")

    profile = await extract_style_profile(sample, cfg)

    old: dict = {}
    if story.style_constraint:
        try:
            parsed = _json.loads(story.style_constraint)
            if isinstance(parsed, dict):
                old = parsed
        except Exception:
            old = {}
    merged = {**old, "style_profile": profile}
    story.style_constraint = _json.dumps(merged, ensure_ascii=False)
    db.commit()
    return {"ok": True, "constraint": merged}
