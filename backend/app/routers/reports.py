"""分析报告子路由：ReACT Agent 生成结构化分析报告。

从 prediction.py 拆分出，负责 JSON 和 Markdown 两种输出格式。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.models.chapter import Chapter
from app.models.story import Story
from app.services.report_agent import generate_analysis_report
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api", tags=["reports"], dependencies=[Depends(get_current_user)])


@router.post("/stories/{story_id}/analysis-report")
async def analysis_report(
    request: Request,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """ReACT 报告 Agent：规划大纲 → 逐章检索+生成 → 总结。"""
    # 快速检查：确保故事有章节
    first_chapter = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .limit(1)
        .first()
    )
    if not first_chapter:
        from app.exceptions import BadRequest
        raise BadRequest("没有章节内容可供分析")

    report = await generate_analysis_report(cfg, story_id=story.id)
    return report.to_dict()


@router.get("/stories/{story_id}/analysis-report/markdown")
async def analysis_report_markdown(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """分析报告 Markdown 格式（可直接下载）。"""
    # 快速检查：确保故事有章节
    first_chapter = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .limit(1)
        .first()
    )
    if not first_chapter:
        from app.exceptions import BadRequest
        raise BadRequest("没有章节内容可供分析")

    report = await generate_analysis_report(cfg, story_id=story.id)

    return PlainTextResponse(
        content=report.to_markdown(),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="report_story_{story.id}.md"'
        },
    )
