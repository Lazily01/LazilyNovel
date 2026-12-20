"""v2 写章流程路由：写前短细纲 / 单次流式直出 / 举证式审稿 / 单段 Diff 候选。"""
from __future__ import annotations

from collections.abc import AsyncGenerator

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_db, get_owned_story, get_text_config
from app.routers._sse import sse_event, sse_response
from app.routers.stories._router import logger, router  # noqa: F401
from app.services.chapter_v2_pipeline import (
    clean_v2_draft_output,
    generate_short_outline,
    hygiene_warnings_for_v2,
    load_v2_chapter_context,
    refine_paragraph_for_finding,
    review_chapter_evidence,
    stream_chapter_single_pass,
)
from shared.models.story import Story


class ShortOutlineIn(BaseModel):
    guidance: str = ""


class V2DraftIn(BaseModel):
    short_outline: list[dict] = Field(default_factory=list)
    guidance: str = ""
    target_words: int | None = Field(default=None, ge=500, le=20_000)


class EvidenceReviewIn(BaseModel):
    content: str | None = None


class EvidenceRefineIn(BaseModel):
    content: str
    quote: str
    description: str
    suggestion: str = ""


@router.post("/{story_id}/chapters/{chapter_number}/short-outline")
async def generate_short_outline_endpoint(
    chapter_number: int,
    body: ShortOutlineIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """生成 3~6 条可编辑写前短细纲（不改动蓝图或章节正文）。"""
    ctx = load_v2_chapter_context(db, story.id, chapter_number)
    items = await generate_short_outline(ctx, cfg, guidance=body.guidance)
    return {
        "chapter": chapter_number,
        "title": ctx["title"],
        "items": items,
        "has_card": bool(ctx["card_text"]),
        "upcoming_preview": ctx["upcoming_preview"],
    }


@router.post("/{story_id}/chapters/{chapter_number}/v2-draft")
async def stream_v2_draft_endpoint(
    chapter_number: int,
    body: V2DraftIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """精简规则单次流式直出整章正文（SSE：meta / delta / done / error）。"""
    ctx = load_v2_chapter_context(db, story.id, chapter_number)
    target_words = body.target_words or ctx["target_words"]

    async def gen() -> AsyncGenerator[dict, None]:
        yield sse_event("meta", {
            "chapter": chapter_number,
            "title": ctx["title"],
            "target_words": target_words,
        })
        chunks: list[str] = []
        async for delta in stream_chapter_single_pass(
            ctx,
            cfg,
            short_outline=body.short_outline,
            guidance=body.guidance,
            target_words=target_words,
        ):
            chunks.append(delta)
            yield sse_event("delta", {"text": delta})
        cleaned = clean_v2_draft_output("".join(chunks))
        hygiene = hygiene_warnings_for_v2(
            cleaned,
            target_words=target_words,
            canon_names=ctx["canon_names"],
        )
        yield sse_event("done", {
            "chapter": chapter_number,
            "text": cleaned,
            "hygiene": hygiene,
        })

    return sse_response(gen())


@router.post("/{story_id}/chapters/{chapter_number}/evidence-review")
async def evidence_review_endpoint(
    chapter_number: int,
    body: EvidenceReviewIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """运行举证式客观一致性审稿（优先审传入的当前编辑器正文）。"""
    ctx = load_v2_chapter_context(db, story.id, chapter_number)
    chapter_text = body.content if body.content is not None else ctx["existing_body"]
    return await review_chapter_evidence(ctx, chapter_text, cfg)


@router.post("/{story_id}/chapters/{chapter_number}/evidence-refine")
async def evidence_refine_endpoint(
    chapter_number: int,
    body: EvidenceRefineIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    cfg=Depends(get_text_config),
):
    """针对单条举证问题生成最小单段 before/after diff（不自动落库）。"""
    ctx = load_v2_chapter_context(db, story.id, chapter_number)
    return await refine_paragraph_for_finding(
        ctx,
        body.content,
        quote=body.quote,
        description=body.description,
        suggestion=body.suggestion,
        cfg=cfg,
    )


class SkillValidateIn(BaseModel):
    markdown: str
    name: str = "自定义技能"
    stages: list[str] = Field(default_factory=lambda: ["drafting"])


class StorySkillsSaveIn(BaseModel):
    skills: list[dict] = Field(default_factory=list)


@router.post("/{story_id}/skills/validate")
def validate_prompt_skill_endpoint(
    body: SkillValidateIn,
    story: Story = Depends(get_owned_story),
):
    """校验并预览纯提示词 SKILL.md（自动剥离任何脚本/工具声明，绝不执行代码）。"""
    from app.exceptions import BadRequest
    from app.services.writing_skills import parse_prompt_skill_markdown

    try:
        return parse_prompt_skill_markdown(
            body.markdown,
            fallback_name=body.name,
            fallback_stages=body.stages,
        )
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


@router.get("/{story_id}/skills")
def get_story_skills_endpoint(
    story: Story = Depends(get_owned_story),
):
    """读取当前作品挂载的分阶段纯提示词技能列表。"""
    from app.services.writing_skills import VALID_STAGES, get_story_stage_skills

    return {
        "story_id": story.id,
        "valid_stages": list(VALID_STAGES),
        "skills": get_story_stage_skills(story),
    }


@router.put("/{story_id}/skills")
def save_story_skills_endpoint(
    body: StorySkillsSaveIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存当前作品的分阶段纯提示词技能（仅存文本，拒绝脚本与工具执行字段）。"""
    from app.exceptions import BadRequest
    from app.services.writing_skills import save_story_stage_skills

    try:
        saved = save_story_stage_skills(story, body.skills)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    db.commit()
    return {"ok": True, "skills": saved}
