"""分析结果持久化路由：保存 / 列出最近分析结果。

右侧栏「最近分析结果」区的数据源：跨会话可回溯，不再是一次性输出。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story
from app.models.analysis_result import AnalysisResult
from shared.models.chapter import Chapter
from shared.models.story import Story

router = APIRouter(prefix="/api/stories", tags=["analysis-results"], dependencies=[Depends(get_current_user)])

# 每类分析结果最多保留条数：payload 可能很大（图谱/大纲全量 JSON），
# 不设上限会无限膨胀；超出后裁掉最旧，保留最近 N 条可回溯。
MAX_RESULTS_PER_TYPE = 50


# ─── Schema ─────────────────────────────────────────
class SaveAnalysisResultIn(BaseModel):
    analysis_type: str = Field(..., description="consistency | foreshadowing | outline | timeline | mindmap | graph")
    chapter_id: int | None = None
    summary: str = ""
    payload: dict | list | None = None
    findings_count: int = 0


class AnalysisResultOut(BaseModel):
    id: int
    analysis_type: str
    chapter_id: int | None = None
    chapter_title: str = ""
    summary: str
    findings_count: int
    created_at: str


class AnalysisResultDetailOut(AnalysisResultOut):
    payload: dict | list | None = None


class AnalysisResultListResponse(BaseModel):
    results: list[AnalysisResultOut]


# ─── 路由 ───────────────────────────────────────────
@router.post("/{story_id}/analysis-results", response_model=AnalysisResultOut)
def save_analysis_result(
    body: SaveAnalysisResultIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存一条分析结果。"""
    import json

    record = AnalysisResult(
        story_id=story.id,
        chapter_id=body.chapter_id,
        analysis_type=body.analysis_type,
        summary=body.summary[:2000],
        payload=json.dumps(body.payload, ensure_ascii=False) if body.payload is not None else None,
        findings_count=body.findings_count,
    )
    db.add(record)
    db.commit()
    # 保留上限：同类结果超出 MAX_RESULTS_PER_TYPE 时裁掉最旧
    excess_ids = [
        row_id
        for (row_id,) in (
            db.query(AnalysisResult.id)
            .filter(
                AnalysisResult.story_id == story.id,
                AnalysisResult.analysis_type == body.analysis_type,
                AnalysisResult.id != record.id,
            )
            .order_by(AnalysisResult.created_at.desc(), AnalysisResult.id.desc())
            .offset(MAX_RESULTS_PER_TYPE - 1)
            .all()
        )
    ]
    if excess_ids:
        db.query(AnalysisResult).filter(AnalysisResult.id.in_(excess_ids)).delete(
            synchronize_session=False
        )
        db.commit()
    db.refresh(record)
    return _to_out(record)


@router.get("/{story_id}/analysis-results", response_model=AnalysisResultListResponse)
def list_analysis_results(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    limit: int = Query(20, ge=1, le=100),
):
    """列出最近的分析结果（按时间倒序）。"""
    records = (
        db.query(AnalysisResult)
        .filter(AnalysisResult.story_id == story.id)
        .order_by(AnalysisResult.created_at.desc())
        .limit(limit)
        .all()
    )
    # 章节标题一次 IN 查询拿齐，避免每条结果一次 db.get 的 N+1
    chapter_ids = [r.chapter_id for r in records if r.chapter_id]
    title_map: dict[int, str] = {}
    if chapter_ids:
        title_map = {
            ch.id: ch.title or f"第{ch.chapter_number}章"
            for ch in db.query(Chapter).filter(Chapter.id.in_(chapter_ids)).all()
        }
    return AnalysisResultListResponse(
        results=[_to_out(r, title_map.get(r.chapter_id, "")) for r in records]
    )


@router.get("/{story_id}/analysis-results/{result_id}", response_model=AnalysisResultDetailOut)
def get_analysis_result_detail(
    result_id: int,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """获取单条分析结果的完整 payload（前端「查看详情」用）。"""
    from app.exceptions import NotFound

    record = (
        db.query(AnalysisResult)
        .filter(AnalysisResult.id == result_id, AnalysisResult.story_id == story.id)
        .first()
    )
    if not record:
        raise NotFound("Analysis result not found")
    chapter_title = ""
    if record.chapter_id:
        chapter = db.get(Chapter, record.chapter_id)
        if chapter:
            chapter_title = chapter.title or f"第{chapter.chapter_number}章"
    return AnalysisResultDetailOut(
        id=record.id,
        analysis_type=record.analysis_type,
        chapter_id=record.chapter_id,
        chapter_title=chapter_title,
        summary=record.summary or "",
        findings_count=record.findings_count,
        created_at=record.created_at.isoformat() if record.created_at else "",
        payload=_parse_payload(record.payload),
    )


def _parse_payload(raw: str | None) -> dict | list | None:
    if not raw:
        return None
    try:
        import json
        return json.loads(raw)
    except Exception:
        return None


# ─── 序列化辅助 ─────────────────────────────────────
def _to_out(record: AnalysisResult, chapter_title: str = "") -> AnalysisResultOut:
    return AnalysisResultOut(
        id=record.id,
        analysis_type=record.analysis_type,
        chapter_id=record.chapter_id,
        chapter_title=chapter_title,
        summary=record.summary or "",
        findings_count=record.findings_count,
        created_at=record.created_at.isoformat() if record.created_at else "",
    )
