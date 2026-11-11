"""章节质量评分接口：给任意正文一份可重复的体检 + 可选七维盲评。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_text_config_for_task
from app.models.task_model import TASK_AGENT
from app.services import quality_scoring
from shared.models.user import User

router = APIRouter(prefix="/api", tags=["quality"])


class QualityScoreIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=200_000)
    hero: str = ""
    style_pack_id: str = ""
    chapter_title: str = ""
    premise: str = ""
    # 显式开启才调模型；默认只跑确定性体征，便于批量/离线比较。
    with_llm: bool = False


@router.post("/quality/score")
async def score_quality(
    payload: QualityScoreIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """正文 → 字数/对话/句长/段长/比喻/身体反应 + 目标区间通过项。

    with_llm=true 时追加七维盲评（开篇钩子/对话/人物声音/场景/章末/一致性/人味）。
    """
    result = quality_scoring.score_text(
        payload.text,
        hero=payload.hero,
        style_pack_id=payload.style_pack_id,
    )
    if payload.with_llm:
        cfg = get_text_config_for_task(user, db, TASK_AGENT)
        result["rubric"] = await quality_scoring.score_with_llm(
            payload.text,
            cfg,
            chapter_title=payload.chapter_title,
            premise=payload.premise,
        )
    return result
