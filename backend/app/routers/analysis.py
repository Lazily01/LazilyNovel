"""
章节分析 API 路由：时间线提取 + 情节脑图 + 一致性检查 + 短剧改编 + 分镜脚本。
"""
from __future__ import annotations

import json as _json

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_chapter, get_owned_story, get_text_config
from app.models.chapter import Chapter
from app.models.story import Story
from app.routers._sse import sse_event, sse_response
from app.services.analysis_service import extract_mindmap, extract_timeline
from app.services.consistency_service import check_chapter_consistency, revise_sentence
from app.services.novel_graph_service import get_story_world_state
from app.services.script_service import convert_to_script_stream, html_to_plain
from app.services.storyboard_service import generate_storyboard_script, format_storyboard_markdown
from app.services.style_service import format_style_for_prompt
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api/stories", tags=["analysis"], dependencies=[Depends(get_current_user)])
chapter_router = APIRouter(prefix="/api/chapters", tags=["analysis"], dependencies=[Depends(get_current_user)])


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
    db: Session = Depends(get_db),
):
    """对当前章节做与已有设定的一致性检查。

    后端流程：
    1. 取该章节正文（HTML → 纯文本）
    2. 拉故事的 world_state（角色 / 伏笔 / 关键冲突 / 关键事件）
    3. 喂给 LLM 让它输出冲突列表（JSON 数组）
    4. 解析、过滤、返回；同时落一条 AnalysisResult 供右侧栏「最近分析结果」回溯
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
    _save_consistency_result(db, chapter, findings, has_world_state)
    return ConsistencyResponse(
        findings=[ConsistencyFinding(**f) for f in findings],
        chapter_id=chapter.id,
        chapter_title=chapter.title or f"第{chapter.chapter_number}章",
        has_world_state=has_world_state,
    )


def _save_consistency_result(db: Session, chapter: Chapter, findings: list[dict], has_world_state: bool) -> None:
    """一致性检查完成后自动落库，供「最近分析结果」区展示与回溯。"""
    from app.models.analysis_result import AnalysisResult

    high = sum(1 for f in findings if f.get("severity") == "high")
    medium = sum(1 for f in findings if f.get("severity") == "medium")
    total = len(findings)
    if total == 0:
        summary = ("已完成检查，未发现与设定的冲突" if has_world_state
                   else "作品记忆中暂无设定数据，未检查出冲突")
    else:
        parts = [f"发现 {total} 处冲突"]
        if high:
            parts.append(f"严重 {high}")
        if medium:
            parts.append(f"一般 {medium}")
        summary = "，".join(parts)

    record = AnalysisResult(
        story_id=chapter.story_id,
        chapter_id=chapter.id,
        analysis_type="consistency",
        summary=summary,
        payload=_json.dumps(findings, ensure_ascii=False),
        findings_count=total,
    )
    db.add(record)
    db.commit()


# ─── 修稿建议 ─────────────────────────────────
class ReviseRequest(BaseModel):
    sentence: str
    issue: str
    context_before: str = ""
    context_after: str = ""


class ReviseResponse(BaseModel):
    original: str
    suggestion: str
    explanation: str


@chapter_router.post("/{chapter_id}/revise", response_model=ReviseResponse)
async def revise_chapter_sentence(
    body: ReviseRequest,
    chapter: Chapter = Depends(get_owned_chapter),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """根据一致性检查发现的冲突，生成单句修稿建议。"""
    result = await revise_sentence(
        sentence=body.sentence,
        issue=body.issue,
        context_before=body.context_before,
        context_after=body.context_after,
        cfg=cfg,
    )
    return ReviseResponse(**result)


# ─── 短剧剧本转换 ─────────────────────────────
class ConvertScriptRequest(BaseModel):
    chapter_ids: list[int] = Field(..., min_length=1)
    style: str = Field("竖屏短剧", description="竖屏短剧 / 横屏短剧 / 广播剧剧本")
    max_episodes: int = Field(1, ge=1, le=10)


@router.post("/{story_id}/convert-script")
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
        from app.exceptions import BadRequest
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
        from app.exceptions import BadRequest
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
