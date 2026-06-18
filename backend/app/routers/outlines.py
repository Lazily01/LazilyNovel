"""
大纲 API 路由。
- 保存/读取大纲（复用 Story.plots JSON 字段）
- 大纲偏离检测（调用 LLM 比对章节内容与大纲）
- 大纲自动生成
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from app.models.story import Story
from app.models.user import User
from app.services.outline_service import (
    detect_deviation,
    generate_outline,
    parse_outline,
    serialize_outline,
)
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api/stories", tags=["outlines"])


# ─── Schema ─────────────────────────────────────────
class OutlineNode(BaseModel):
    id: str
    text: str
    order: int = 0
    parent_id: str | None = Field(default=None, alias="parentId")

    model_config = {"populate_by_name": True}


class OutlineSaveRequest(BaseModel):
    nodes: list[OutlineNode]


class OutlineResponse(BaseModel):
    story_id: int
    nodes: list[OutlineNode]


class DeviationCheckRequest(BaseModel):
    chapter_content: str


class DeviationResultOut(BaseModel):
    score: int
    status: str  # on_track | slight_deviation | major_deviation
    summary: str
    affected_outline_points: list[str] = Field(default_factory=list)
    suggestion: str


class OutlineGenerateRequest(BaseModel):
    title: str = ""
    description: str = ""
    genre: str = ""
    era: str = ""


class OutlineGenerateResponse(BaseModel):
    nodes: list[OutlineNode]


# ─── 路由 ───────────────────────────────────────────
@router.get("/{story_id}/outline", response_model=OutlineResponse)
def get_outline(story: Story = Depends(get_owned_story)):
    """获取故事大纲。"""
    nodes = parse_outline(story.plots)
    return OutlineResponse(story_id=story.id, nodes=nodes)


@router.put("/{story_id}/outline", response_model=OutlineResponse)
def save_outline(
    body: OutlineSaveRequest,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存故事大纲。"""
    story = db.get(Story, story.id)  # 重新获取，确保在当前 session 中
    story.plots = serialize_outline([n.model_dump(by_alias=True) for n in body.nodes])
    db.commit()
    db.refresh(story)
    nodes = parse_outline(story.plots)
    return OutlineResponse(story_id=story.id, nodes=nodes)


@router.post("/{story_id}/outline/check", response_model=DeviationResultOut)
async def check_deviation(
    body: DeviationCheckRequest,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """检测当前章节内容与大纲的偏离程度。"""
    outline = parse_outline(story.plots)
    result = await detect_deviation(outline, body.chapter_content, cfg)
    return DeviationResultOut(**result)


@router.post("/{story_id}/outline/generate", response_model=OutlineGenerateResponse)
async def generate_story_outline(
    body: OutlineGenerateRequest,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
):
    """根据故事信息自动生成大纲，同时保存到数据库。"""
    story_info_parts = []
    if body.title:
        story_info_parts.append(f"标题：{body.title}")
    if body.description:
        story_info_parts.append(f"简介：{body.description}")
    if body.genre:
        story_info_parts.append(f"类型：{body.genre}")
    if body.era:
        story_info_parts.append(f"时代背景：{body.era}")
    story_info = "\n".join(story_info_parts) if story_info_parts else "未命名故事"

    nodes = await generate_outline(story_info, cfg)

    # 保存到大纲字段
    s = db.get(Story, story.id)
    s.plots = serialize_outline(nodes)
    db.commit()

    return OutlineGenerateResponse(nodes=nodes)
