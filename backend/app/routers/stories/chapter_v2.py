"""v2 写章流程路由：写前短细纲 / 单次流式直出 / 举证式审稿 / 单段 Diff 候选。"""
from __future__ import annotations

from collections.abc import AsyncGenerator

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, get_owned_story, get_text_config_for_task
from app.models.task_model import TASK_BEATS, TASK_CHECK, TASK_REVISE, TASK_WRITE
from shared.models.user import User
from app.routers._sse import sse_event, sse_response
from app.routers.stories._router import logger, router  # noqa: F401
from app.services import scene_draft
from app.services.chapter_v2_pipeline import (
    adjust_chapter_length,
    auto_trim_excess_similes,
    clean_v2_draft_output,
    generate_short_outline,
    generate_story_branches,
    hygiene_warnings_for_v2,
    load_v2_chapter_context_async,
    polish_paragraph_for_slop,
    refine_paragraph_for_finding,
    review_chapter_evidence,
    stream_chapter_single_pass,
)
from app.services.prose_hygiene_lint import scan_prose_slop
from app.services.chapter_v2_state import (
    add_chapter_exemption,
    chapter_plan_signature,
    compute_prose_sha256,
    get_v2_chapter_state,
    remove_chapter_exemption,
    save_evidence_review_state,
    save_short_outline_state,
)
from shared.models.story import Story


class ShortOutlineIn(BaseModel):
    guidance: str = ""


class ShortOutlineSaveIn(BaseModel):
    plan_signature: str | None = None
    items: list[dict] = Field(default_factory=list)
    guidance: str | None = None
    upcoming_preview: str | None = None


class BranchesIn(BaseModel):
    guidance: str = ""
    avoid_labels: list[str] = Field(default_factory=list)


class LengthAdjustIn(BaseModel):
    content: str
    target_words: int | None = Field(default=None, ge=500, le=20_000)
    direction: str | None = None


class ExemptionIn(BaseModel):
    category: str = "logic"
    quote: str = ""
    title: str = ""
    reason: str = ""


class ProseLintIn(BaseModel):
    content: str | None = None


class ProsePolishDiffIn(BaseModel):
    content: str
    quote: str
    reason: str


class CharacterVoiceItem(BaseModel):
    name: str
    speech_habit: str = ""
    voice_sample: str = ""


class CharacterVoicesSaveIn(BaseModel):
    voices: list[CharacterVoiceItem] = Field(default_factory=list)


class V2DraftIn(BaseModel):
    plan_signature: str | None = None
    short_outline: list[dict] = Field(default_factory=list)
    guidance: str = ""
    target_words: int | None = Field(default=None, ge=500, le=20_000)


class EvidenceReviewIn(BaseModel):
    content: str | None = None
    reviewer_endpoint_id: int | None = None


class EvidenceRefineIn(BaseModel):
    content: str
    quote: str
    description: str
    suggestion: str = ""


@router.get("/{story_id}/chapters/{chapter_number}/v2-state")
def get_v2_state_endpoint(
    chapter_number: int,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """读取章节已持久化的短细纲、最近举证审稿快照与版本化作者豁免。"""
    return get_v2_chapter_state(db, story.id, chapter_number)


@router.put("/{story_id}/chapters/{chapter_number}/short-outline")
def save_short_outline_endpoint(
    chapter_number: int,
    body: ShortOutlineSaveIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """持久化作者编辑后的写前短细纲（复用 analysis_results，零迁移）。"""
    if body.plan_signature and body.plan_signature != chapter_plan_signature(db, story.id, chapter_number):
        from app.exceptions import Conflict

        raise Conflict("章纲已变化，请重新打开本章核对细纲")
    saved = save_short_outline_state(
        db,
        story.id,
        chapter_number,
        body.items,
        guidance=body.guidance,
        upcoming_preview=body.upcoming_preview,
    )
    db.commit()
    return {"ok": True, "chapter": chapter_number, **saved}


@router.post("/{story_id}/chapters/{chapter_number}/short-outline")
async def generate_short_outline_endpoint(
    chapter_number: int,
    body: ShortOutlineIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """生成 3~6 条可编辑写前短细纲并持久化（优先走「节拍规划」任务模型路由）。"""
    cfg = get_text_config_for_task(user, db, task=TASK_BEATS)
    signature = chapter_plan_signature(db, story.id, chapter_number)
    ctx = await load_v2_chapter_context_async(db, story.id, chapter_number)
    items = await generate_short_outline(ctx, cfg, guidance=body.guidance)
    db.expire_all()
    if signature != chapter_plan_signature(db, story.id, chapter_number):
        from app.exceptions import Conflict

        raise Conflict("章纲已经修改，请按最新章纲重新生成细纲")
    save_short_outline_state(
        db,
        story.id,
        chapter_number,
        items,
        guidance=body.guidance,
        upcoming_preview=ctx["upcoming_preview"],
    )
    db.commit()
    return {
        "chapter": chapter_number,
        "title": ctx["title"],
        "items": items,
        "has_card": bool(ctx["card_text"]),
        "upcoming_preview": ctx["upcoming_preview"],
        "prev_chapter_sha256": ctx.get("prev_chapter_sha256", ""),
    }


@router.post("/{story_id}/chapters/{chapter_number}/branches")
async def generate_branches_endpoint(
    chapter_number: int,
    body: BranchesIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """写前推演 3 条差异明显的本章走向方案（优先走「节拍规划」任务模型路由）。"""
    cfg = get_text_config_for_task(user, db, task=TASK_BEATS)
    ctx = await load_v2_chapter_context_async(db, story.id, chapter_number)
    return await generate_story_branches(
        ctx,
        cfg,
        guidance=body.guidance,
        avoid_labels=body.avoid_labels,
    )


@router.post("/{story_id}/chapters/{chapter_number}/v2-draft")
async def stream_v2_draft_endpoint(
    chapter_number: int,
    body: V2DraftIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """精简规则单次流式直出整章正文（优先走「正文写作」任务模型路由，携带该模型专属避坑备忘）。"""
    cfg = get_text_config_for_task(user, db, task=TASK_WRITE)
    ctx = await load_v2_chapter_context_async(db, story.id, chapter_number)
    if body.plan_signature and body.plan_signature != chapter_plan_signature(db, story.id, chapter_number):
        from app.exceptions import Conflict

        raise Conflict("章纲已变化，请重新打开本章核对细纲")
    target_words = body.target_words or ctx["target_words"]
    planner = None
    if scene_draft.enabled(ctx) and not body.short_outline:
        planner = get_text_config_for_task(user, db, task=TASK_BEATS)

    async def gen() -> AsyncGenerator[dict, None]:
        yield sse_event("meta", {
            "chapter": chapter_number,
            "title": ctx["title"],
            "target_words": target_words,
            "writer_model": cfg.model,
        })
        chunks: list[str] = []
        async for delta in stream_chapter_single_pass(
            ctx,
            cfg,
            planner=planner,
            short_outline=body.short_outline,
            guidance=body.guidance,
            target_words=target_words,
            reasoning_effort=getattr(cfg, "reasoning_effort", None),
        ):
            chunks.append(delta)
            yield sse_event("delta", {"text": delta})
        cleaned = clean_v2_draft_output("".join(chunks))
        cleaned, trimmed_similes = await auto_trim_excess_similes(ctx, cleaned, cfg)
        hygiene = hygiene_warnings_for_v2(
            cleaned,
            target_words=target_words,
            canon_names=ctx["canon_names"],
            preserves_figurative=bool(ctx.get("preserves_figurative")),
            avoid_terms=ctx.get("avoid_terms"),
        )
        from app.services.style_fingerprint import score_voice_and_drift

        voice_report = score_voice_and_drift(
            cleaned,
            baseline=ctx.get("style_baseline"),
            avoid_terms=ctx.get("avoid_terms"),
            family_vector=ctx.get("voice_family_vector"),
            prev_texts=ctx.get("prev_texts") or [],
            canon_names=ctx.get("canon_names"),
            preserves_figurative=bool(ctx.get("preserves_figurative")),
        )
        yield sse_event("done", {
            "chapter": chapter_number,
            "text": cleaned,
            "hygiene": hygiene,
            "trimmed_similes": trimmed_similes,
            "voice_report": voice_report,
        })

    return sse_response(gen())


@router.post("/{story_id}/chapters/{chapter_number}/evidence-review")
async def evidence_review_endpoint(
    chapter_number: int,
    body: EvidenceReviewIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """运行举证式客观一致性审稿（支持指定异源模型或跟随「检测验收」任务路由）。"""
    writer_cfg = get_text_config_for_task(user, db, task=TASK_WRITE)
    reviewer_cfg = get_text_config_for_task(
        user,
        db,
        task=TASK_CHECK,
        endpoint_id=body.reviewer_endpoint_id,
    )
    same_as_writer = (
        (reviewer_cfg.base_url or "").rstrip("/") == (writer_cfg.base_url or "").rstrip("/")
        and (reviewer_cfg.model or "") == (writer_cfg.model or "")
    )
    ctx = await load_v2_chapter_context_async(db, story.id, chapter_number)
    chapter_text = body.content if body.content is not None else ctx["existing_body"]
    result = await review_chapter_evidence(ctx, chapter_text, reviewer_cfg)
    result["reviewer_model"] = reviewer_cfg.model
    result["reviewer_name"] = reviewer_cfg.display_name or reviewer_cfg.model
    result["writer_model"] = writer_cfg.model
    result["same_as_writer"] = same_as_writer
    saved = save_evidence_review_state(
        db,
        story.id,
        chapter_number,
        result,
        prose_sha256=compute_prose_sha256(chapter_text),
    )
    db.commit()
    return saved


@router.post("/{story_id}/chapters/{chapter_number}/evidence-refine")
async def evidence_refine_endpoint(
    chapter_number: int,
    body: EvidenceRefineIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """针对单条举证问题生成最小单段/邻段 before/after diff（优先走「修订打磨」任务模型路由）。"""
    cfg = get_text_config_for_task(user, db, task=TASK_REVISE)
    ctx = await load_v2_chapter_context_async(db, story.id, chapter_number)
    return await refine_paragraph_for_finding(
        ctx,
        body.content,
        quote=body.quote,
        description=body.description,
        suggestion=body.suggestion,
        cfg=cfg,
    )


@router.post("/{story_id}/chapters/{chapter_number}/adjust-length")
async def adjust_length_endpoint(
    chapter_number: int,
    body: LengthAdjustIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """针对偏短/偏长卫生提示生成非破坏性局部增补/精简 diff（优先走「修订打磨」任务模型路由）。"""
    cfg = get_text_config_for_task(user, db, task=TASK_REVISE)
    ctx = await load_v2_chapter_context_async(db, story.id, chapter_number)
    return await adjust_chapter_length(
        ctx,
        body.content,
        cfg,
        target_words=body.target_words,
        direction=body.direction,
    )


@router.post("/{story_id}/chapters/{chapter_number}/exemptions")
def add_exemption_endpoint(
    chapter_number: int,
    body: ExemptionIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """登记作者豁免（按类别+引用+标题指纹与当前规则版本持久化）。"""
    res = add_chapter_exemption(
        db,
        story.id,
        chapter_number,
        category=body.category,
        quote=body.quote,
        title=body.title,
        reason=body.reason,
    )
    db.commit()
    return {"ok": True, **res}


@router.delete("/{story_id}/chapters/{chapter_number}/exemptions/{exemption_key}")
def remove_exemption_endpoint(
    chapter_number: int,
    exemption_key: str,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """撤销某条作者审稿豁免。"""
    items = remove_chapter_exemption(db, story.id, chapter_number, exemption_key)
    db.commit()
    return {"ok": True, "items": items}


@router.post("/{story_id}/chapters/{chapter_number}/prose-lint")
def prose_lint_endpoint(
    chapter_number: int,
    body: ProseLintIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """零 LLM 跨章表达去重与高频套话扫描（比喻复用/负向平行连发/动作口癖/收尾雷同/样章漂移）。"""
    from app.services.chapter_v2_pipeline import load_v2_chapter_context
    from app.services.style_fingerprint import score_voice_and_drift

    ctx = load_v2_chapter_context(db, story.id, chapter_number)
    text = body.content if body.content is not None else ctx["existing_body"]
    lint = scan_prose_slop(
        text,
        ctx.get("prev_texts") or [],
        ctx.get("canon_names"),
        avoid_terms=ctx.get("avoid_terms"),
    )
    voice = score_voice_and_drift(
        text,
        baseline=ctx.get("style_baseline"),
        avoid_terms=ctx.get("avoid_terms"),
        family_vector=ctx.get("voice_family_vector"),
        prev_texts=ctx.get("prev_texts") or [],
        canon_names=ctx.get("canon_names"),
        preserves_figurative=bool(ctx.get("preserves_figurative")),
    )
    return {
        "chapter": chapter_number,
        **lint,
        **voice,
    }


@router.post("/{story_id}/chapters/{chapter_number}/prose-polish-diff")
async def prose_polish_diff_endpoint(
    chapter_number: int,
    body: ProsePolishDiffIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """针对单条表达去重提醒生成快速单段 Diff（优先走「修订打磨」任务模型路由）。"""
    from app.services.chapter_v2_pipeline import load_v2_chapter_context

    cfg = get_text_config_for_task(user, db, task=TASK_REVISE)
    ctx = load_v2_chapter_context(db, story.id, chapter_number)
    return await polish_paragraph_for_slop(
        ctx,
        body.content,
        quote=body.quote,
        reason=body.reason,
        cfg=cfg,
    )


@router.get("/{story_id}/character-voices")
def get_character_voices_endpoint(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """读取主要角色的 2 行说话毛病卡（合并蓝图 characters_state 与角色档案，零迁移）。"""
    from app.services.blueprint_service import get_story_blueprint
    from app.services.chapter_v2_pipeline import _parse_profile_characters

    bp = get_story_blueprint(db, story.id) or {}
    profile_chars = _parse_profile_characters(getattr(story, "character_profiles", None))
    prof_by_name = {
        str(p.get("name") or "").strip(): p
        for p in profile_chars
        if str(p.get("name") or "").strip()
    }
    voices: list[dict[str, str]] = []
    seen: set[str] = set()
    for c in bp.get("characters_state") or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        prof = prof_by_name.get(name) or {}
        voices.append({
            "name": name,
            "role": str(c.get("role") or c.get("role_type") or prof.get("roleType") or "").strip(),
            "speech_habit": str(c.get("speech_habit") or c.get("voice") or prof.get("speechHabit") or "").strip(),
            "voice_sample": str(c.get("voice_sample") or c.get("catchphrase") or prof.get("voiceSample") or "").strip(),
        })
    for prof in profile_chars:
        name = str(prof.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        role_raw = str(prof.get("roleType") or "").strip()
        voices.append({
            "name": name,
            "role": "主要角色" if role_raw == "main" else "次要角色" if role_raw == "secondary" else role_raw,
            "speech_habit": str(prof.get("speechHabit") or "").strip(),
            "voice_sample": str(prof.get("voiceSample") or "").strip(),
        })
    return {"story_id": story.id, "voices": voices}


@router.put("/{story_id}/character-voices")
def save_character_voices_endpoint(
    body: CharacterVoicesSaveIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """保存主要角色的说话习惯与典型台词样例（同步写回蓝图 characters_state 与角色档案 JSON）。"""
    import json
    from app.services.blueprint_service import get_story_blueprint, save_story_blueprint

    bp = get_story_blueprint(db, story.id) or {}
    chars = list(bp.get("characters_state") or [])
    by_name = {
        str(c.get("name") or "").strip(): c
        for c in chars
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    }
    updates: dict[str, tuple[str, str]] = {}
    for v in body.voices:
        name = v.name.strip()[:60]
        if not name:
            continue
        habit = v.speech_habit.strip()[:120]
        sample = v.voice_sample.strip()[:120]
        updates[name] = (habit, sample)
        target = by_name.get(name)
        if target is None:
            target = {"name": name, "role": "", "state": ""}
            chars.append(target)
            by_name[name] = target
        target["speech_habit"] = habit
        target["voice_sample"] = sample
    bp["characters_state"] = chars
    version = save_story_blueprint(db, story.id, bp, base_version=bp.get("version"))

    raw_prof = (getattr(story, "character_profiles", None) or "").strip()
    if updates and raw_prof.startswith("{"):
        try:
            doc = json.loads(raw_prof)
            if isinstance(doc, dict) and isinstance(doc.get("characters"), list):
                touched = False
                for p in doc["characters"]:
                    if not isinstance(p, dict):
                        continue
                    nm = str(p.get("name") or "").strip()
                    if nm in updates:
                        p["speechHabit"], p["voiceSample"] = updates[nm]
                        touched = True
                if touched:
                    story.character_profiles = json.dumps(doc, ensure_ascii=False, indent=2)
        except (TypeError, ValueError):
            pass

    db.commit()
    return {"ok": True, "version": version}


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
