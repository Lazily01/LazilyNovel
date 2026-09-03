"""
大纲 API 路由。
- 保存/读取大纲（复用 Story.plots JSON 字段）
- 大纲自动生成 / AI 修订（按作者意见）
- 大纲与正文一致性检查（LLM 比对）
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from shared.models.chapter import Chapter
from shared.models.story import Story
from app.services.outline_service import (
    generate_outline,
    parse_outline,
    serialize_outline,
)
from app.services.prompts import OUTLINE_CHECK_PROMPT, OUTLINE_REVISE_PROMPT
from app.services.text_model import TextModelConfig, complete_chat

router = APIRouter(prefix="/api/stories", tags=["outlines"], dependencies=[Depends(get_current_user)])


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


class OutlineGenerateRequest(BaseModel):
    title: str = ""
    description: str = ""
    genre: str = ""
    era: str = ""


class OutlineGenerateResponse(BaseModel):
    nodes: list[OutlineNode]


class OutlineReviseRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=500)


class OutlineCheckIssue(BaseModel):
    outline_node: str = ""
    chapter_number: int | None = None
    issue: str = ""


class OutlineCheckResponse(BaseModel):
    summary: str = ""
    issues: list[OutlineCheckIssue] = []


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


@router.post("/{story_id}/outline/revise", response_model=OutlineGenerateResponse)
async def revise_outline(
    body: OutlineReviseRequest,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """按作者修改意见修订大纲（LLM），返回新大纲节点，不落库（前端确认后 save）。"""
    current = parse_outline(story.plots)
    if not current:
        from app.exceptions import BadRequest
        raise BadRequest("还没有大纲，请先生成或编写大纲")
    context = (
        f"作品：《{story.title}》\n"
        f"简介：{(story.description or '')[:300]}\n\n"
        f"【当前大纲（JSON 数组）】\n{json.dumps(current, ensure_ascii=False)[:6000]}\n\n"
        f"【作者修改意见】\n{body.instruction.strip()}"
    )
    raw = await complete_chat(
        [
            {"role": "system", "content": OUTLINE_REVISE_PROMPT},
            {"role": "user", "content": context},
        ],
        cfg,
        timeout=180,
        max_tokens=8192,
    )
    # 复用生成端的 JSON 提取逻辑（容忍 markdown 代码块包裹）
    from app.services.outline_service import _parse_generate_json
    nodes = _parse_generate_json(raw)
    return OutlineGenerateResponse(nodes=nodes)


@router.post("/{story_id}/outline/check", response_model=OutlineCheckResponse)
async def check_outline(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """比对大纲计划与已写章节正文，报告偏差（LLM）。"""
    nodes = parse_outline(story.plots)
    if not nodes:
        from app.exceptions import BadRequest
        raise BadRequest("还没有大纲，无法检查")

    def _render(ns: list[dict]) -> str:
        lines = []
        for n in ns:
            text = str(n.get("text") or "").strip()
            if text:
                indent = "  " if n.get("parentId") else ""
                lines.append(f"{indent}- {text[:120]}")
        return "\n".join(lines)[:4000]

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    written = []
    for c in chapters:
        text = (c.novel_content or "").replace("<p>", "").replace("</p>", "\n").replace("<br>", "\n")
        plain = "".join(text.split("\n"))
        if plain.strip():
            written.append(f"第{c.chapter_number}章《{c.title or ''}》：{plain[:600]}")
    if not written:
        return OutlineCheckResponse(summary="还没有已写正文，无法检查。", issues=[])

    context = (
        f"【大纲计划】\n{_render(nodes)}\n\n"
        f"【已写章节（各章前600字）】\n" + "\n\n".join(written[:20])
    )
    raw = await complete_chat(
        [
            {"role": "system", "content": OUTLINE_CHECK_PROMPT},
            {"role": "user", "content": context},
        ],
        cfg,
        timeout=180,
        max_tokens=2048,
    )
    try:
        parsed = json.loads(raw.strip())
        return OutlineCheckResponse(
            summary=str(parsed.get("summary") or "")[:200],
            issues=[
                OutlineCheckIssue(
                    outline_node=str(i.get("outline_node") or "")[:120],
                    chapter_number=i.get("chapter_number"),
                    issue=str(i.get("issue") or "")[:120],
                )
                for i in (parsed.get("issues") or [])[:20]
            ],
        )
    except (json.JSONDecodeError, AttributeError):
        from app.exceptions import UpstreamError
        raise UpstreamError("一致性检查返回异常，请重试")
