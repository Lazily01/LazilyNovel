"""
章节分析 API 路由：时间线提取 + 情节脑图。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_db, get_owned_story, get_text_config
from app.models.chapter import Chapter
from app.models.story import Story
from app.services.analysis_service import extract_mindmap, extract_timeline
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api/stories", tags=["analysis"])


# ─── Schema ─────────────────────────────────────────
class TimelineEventOut(BaseModel):
    id: str
    time_label: str
    description: str
    characters: list[str] = Field(default_factory=list)
    chapter_index: int = 0


class TimelineResponse(BaseModel):
    events: list[TimelineEventOut]
    time_span: str


class MindmapNodeOut(BaseModel):
    id: str
    type: str  # foreshadow | conflict | turning_point | motivation
    label: str
    description: str
    characters: list[str] = Field(default_factory=list)
    chapter_index: int = 0
    connections: list[str] = Field(default_factory=list)


class MindmapResponse(BaseModel):
    nodes: list[MindmapNodeOut]
    summary: str


class AnalysisRequest(BaseModel):
    """可选：指定要分析的章节 ID 列表。为空则分析全部章节。"""
    chapter_ids: list[int] = Field(default_factory=list)


# ─── 路由 ───────────────────────────────────────────
@router.post("/{story_id}/analysis/timeline", response_model=TimelineResponse)
async def timeline_analysis(
    body: AnalysisRequest,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
):
    """从章节内容中提取时间线。"""
    chapters = _get_chapters(story.id, body.chapter_ids, db)
    result = await extract_timeline(chapters, cfg)
    events = [TimelineEventOut(**ev) for ev in result["events"]]
    return TimelineResponse(events=events, time_span=result["time_span"])


@router.post("/{story_id}/analysis/mindmap", response_model=MindmapResponse)
async def mindmap_analysis(
    body: AnalysisRequest,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
):
    """从章节内容中提取情节脑图。"""
    chapters = _get_chapters(story.id, body.chapter_ids, db)
    result = await extract_mindmap(chapters, cfg)
    nodes = [MindmapNodeOut(**n) for n in result["nodes"]]
    return MindmapResponse(nodes=nodes, summary=result["summary"])


def _get_chapters(story_id: int, chapter_ids: list[int], db: Session) -> list[dict]:
    """获取章节内容供 LLM 分析。"""
    query = db.query(Chapter).filter(Chapter.story_id == story_id)
    if chapter_ids:
        query = query.filter(Chapter.id.in_(chapter_ids))
    chapters = query.order_by(Chapter.chapter_number).all()

    if not chapters:
        return []

    return [
        {
            "chapter_index": ch.chapter_number - 1,
            "title": ch.title or f"第{ch.chapter_number}章",
            "content": ch.content or "",
        }
        for ch in chapters
    ]
