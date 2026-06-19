"""
章节分析 API 路由：时间线提取 + 情节脑图 + 一致性检查。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_db, get_owned_chapter, get_owned_story, get_text_config
from app.models.chapter import Chapter
from app.models.story import Story
from app.services.analysis_service import extract_mindmap, extract_timeline
from app.services.consistency_service import check_chapter_consistency
from app.services.novel_graph_service import get_story_world_state
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api/stories", tags=["analysis"])
chapter_router = APIRouter(prefix="/api/chapters", tags=["analysis"])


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
            "content": ch.novel_content or "",
        }
        for ch in chapters
    ]


# ─── 一致性检查 ───────────────────────────────────
class ConsistencyFinding(BaseModel):
    sentence: str
    issue: str
    severity: str  # "high" | "medium" | "low"


class ConsistencyResponse(BaseModel):
    findings: list[ConsistencyFinding] = Field(default_factory=list)
    chapter_id: int
    chapter_title: str = ""
    has_world_state: bool = False


@chapter_router.post("/{chapter_id}/consistency-check", response_model=ConsistencyResponse)
async def consistency_check(
    chapter: Chapter = Depends(get_owned_chapter),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """对当前章节做与已有设定的一致性检查。

    后端流程：
    1. 取该章节正文（HTML → 纯文本）
    2. 拉故事的 world_state（角色 / 伏笔 / 关键冲突 / 关键事件）
    3. 喂给 LLM 让它输出冲突列表（JSON 数组）
    4. 解析、过滤、返回

    不流式：输出是结构化 JSON，前端展开列表展示更整洁。
    """
    state = await get_story_world_state(chapter.story_id)
    has_world_state = bool(
        (state.get("characters") or [])
        or (state.get("foreshadowing") or [])
    )
    findings = await check_chapter_consistency(
        chapter.novel_content or "",
        state,
        cfg,
    )
    return ConsistencyResponse(
        findings=[ConsistencyFinding(**f) for f in findings],
        chapter_id=chapter.id,
        chapter_title=chapter.title or f"第{chapter.chapter_number}章",
        has_world_state=has_world_state,
    )
