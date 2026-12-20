"""文风样章端点：作者提供样章 → 提取文风配方+指纹 → 存入 story.style_constraint。"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from shared.models.story import Story
from shared.models.user import User
from app.services.style_constraint_schema import dump_constraint, parse_constraint
from app.services.style_fingerprint import extract_style_profile
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api/stories", tags=["style"], dependencies=[Depends(get_current_user)])


class StyleExtractIn(BaseModel):
    sample_text: str = Field(..., min_length=1, max_length=20000)

@router.get("/{story_id}/style")
def get_story_style(story: Story = Depends(get_owned_story)):
    """返回作品当前文风约束（tone + style_profile），供顶栏「文风已锁定」查看详情。"""
    return {"constraint": parse_constraint(story.style_constraint)}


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

    old = parse_constraint(story.style_constraint)
    merged = {
        **old,
        "style_profile": profile,
        # 写章时优先用原文样章做 few-shot（只学句法/节奏，不抄情节）；与 wizard 路径同字段
        "sample_excerpt": sample[:1200],
    }
    story.style_constraint = dump_constraint(merged)
    db.commit()
    return {"ok": True, "constraint": merged}
