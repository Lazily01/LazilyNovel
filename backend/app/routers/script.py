"""短剧剧本转换 + 分镜脚本导出路由。

从 analysis.py 拆出。这两组功能与「分析」无关，属于创作辅助产出。
"""
from __future__ import annotations

import json as _json

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_chapter, get_owned_story, get_text_config
from app.exceptions import BadRequest
from shared.models.chapter import Chapter
from shared.models.story import Story
from app.routers._sse import sse_event, sse_response
from app.services.script_service import convert_to_script_stream, html_to_plain
from app.services.storyboard_service import generate_storyboard_script, format_storyboard_markdown
from app.services.style_service import format_style_for_prompt
from app.services.text_model import TextModelConfig

story_router = APIRouter(prefix="/api/stories", tags=["script"], dependencies=[Depends(get_current_user)])
chapter_router = APIRouter(prefix="/api/chapters", tags=["script"], dependencies=[Depends(get_current_user)])


# ─── 短剧剧本转换 ─────────────────────────────
class ConvertScriptRequest(BaseModel):
    chapter_ids: list[int] = Field(..., min_length=1)
    style: str = Field("竖屏短剧", description="竖屏短剧 / 横屏短剧 / 广播剧剧本")
    max_episodes: int = Field(1, ge=1, le=10)


@story_router.post("/{story_id}/convert-script")
async def convert_script(
    body: ConvertScriptRequest,
    story: Story = Depends(get_owned_story),
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
):
    """将选中章节改编为短剧剧本（SSE 流式输出）。"""
    # 拼接章节正文
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id, Chapter.id.in_(body.chapter_ids))
        .order_by(Chapter.chapter_number)
        .all()
    )
    if not chapters:
        raise BadRequest("未找到指定章节")

    text_parts = []
    for ch in chapters:
        plain = html_to_plain(ch.novel_content or "")
        if plain:
            title = ch.title or f"第{ch.chapter_number}章"
            text_parts.append(f"【{title}】\n{plain}")
    full_text = "\n\n".join(text_parts)

    # 角色设定
    character_profiles = (story.character_profiles or "").strip()

    # 文风约束
    style_constraint_text = ""
    if story.style_constraint:
        try:
            constraint = _json.loads(story.style_constraint)
            style_constraint_text = format_style_for_prompt(constraint)
        except Exception:
            pass

    async def gen():
        async for delta in convert_to_script_stream(
            full_text,
            cfg,
            style=body.style,
            max_episodes=body.max_episodes,
            character_profiles=character_profiles,
            style_constraint=style_constraint_text,
        ):
            yield sse_event("delta", delta)
        yield sse_event("done", "")

    return sse_response(gen())


# ─── 分镜脚本导出 ─────────────────────────────
class StoryboardRequest(BaseModel):
    style: str = Field("竖屏短剧", description="竖屏短剧 / 横屏短剧 / 动画")
    shots_per_scene: int = Field(6, ge=3, le=12)


class StoryboardShot(BaseModel):
    scene: int = 1
    shot: int = 1
    scene_description: str = ""
    camera: str = ""
    action: str = ""
    dialogue: str = ""
    speaker: str = ""
    emotion: str = ""
    duration_sec: float = 3
    image_prompt: str = ""
    video_prompt: str = ""
    sfx: str = ""

    @field_validator("duration_sec", mode="before")
    @classmethod
    def _coerce_duration(cls, v):
        """LLM 可能返回 '3秒' / '3s' / 2.5 等格式，尽量转为数字。"""
        if isinstance(v, str):
            import re as _re
            m = _re.search(r"[\d.]+", v)
            return float(m.group()) if m else 3.0
        try:
            return float(v)
        except (TypeError, ValueError):
            return 3.0


class StoryboardResponse(BaseModel):
    shots: list[StoryboardShot]
    markdown: str
    total_duration_sec: int


@chapter_router.post("/{chapter_id}/storyboard-script", response_model=StoryboardResponse)
async def storyboard_script(
    body: StoryboardRequest,
    chapter: Chapter = Depends(get_owned_chapter),
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
):
    """从章节正文生成结构化分镜脚本。"""
    content = html_to_plain(chapter.novel_content or "")
    if not content:
        raise BadRequest("章节正文为空")

    # 获取角色设定
    story = db.query(Story).filter(Story.id == chapter.story_id).first()
    character_profiles = (story.character_profiles or "").strip() if story else ""

    shots = await generate_storyboard_script(
        content,
        character_profiles,
        cfg,
        style=body.style,
        shots_per_scene=body.shots_per_scene,
    )
    md = format_storyboard_markdown(shots)
    # 容错：跳过无法解析的镜头，避免单个脏数据导致整个请求 500
    parsed_shots: list[StoryboardShot] = []
    for s in shots:
        try:
            parsed_shots.append(StoryboardShot(**s))
        except Exception:
            continue
    total_dur = int(sum(s.duration_sec for s in parsed_shots))
    return StoryboardResponse(
        shots=parsed_shots,
        markdown=md,
        total_duration_sec=total_dur,
    )
