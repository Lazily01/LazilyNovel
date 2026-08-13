"""
章节分析 API 路由：开写状态卡 + 角色快照 + 一致性检查 + 修稿。

短剧剧本转换和分镜脚本导出已拆到 routers/script.py。
"""
from __future__ import annotations

import json as _json

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_chapter, get_owned_story, get_text_config
from app.exceptions import UpstreamError
from app.models.chapter import Chapter
from app.models.story import Story
from app.services.consistency_service import (
    MIN_CHECK_CHARS,
    ConsistencyParseError,
    _strip_html,
    check_chapter_consistency,
    revise_sentence,
)
from app.services.novel_graph_service import get_all_characters, get_story_world_state
from app.services.text_model import TextModelConfig

router = APIRouter(prefix="/api/stories", tags=["analysis"], dependencies=[Depends(get_current_user)])
chapter_router = APIRouter(prefix="/api/chapters", tags=["analysis"], dependencies=[Depends(get_current_user)])

logger = get_logger("routers.analysis")


# ─── 开写状态卡（写之前 30 秒该知道的全部） ──────────
class RecentChapterOut(BaseModel):
    chapter_number: int
    title: str
    word_count: int = 0
    summary: str = ""


class CurrentCharacterOut(BaseModel):
    name: str
    summary: str = ""


class PendingForeshadowingOut(BaseModel):
    name: str
    summary: str = ""
    uuid: str = ""
    appeared_chapter: int | None = None
    age_chapters: int | None = None


class WritingContextResponse(BaseModel):
    chapter_id: int
    chapter_title: str
    recent_chapters: list[RecentChapterOut] = Field(default_factory=list)
    current_characters: list[CurrentCharacterOut] = Field(default_factory=list)
    pending_foreshadowing: list[PendingForeshadowingOut] = Field(default_factory=list)


@chapter_router.get("/{chapter_id}/writing-context", response_model=WritingContextResponse)
async def chapter_writing_context(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """开写状态卡：最近章节元信息 + 本章在场角色 + 待回收伏笔（含已隔章节数）。

    纯规则聚合（正则/匹配/截断），不消耗 LLM。摘要不在此生成：
    用户点「生成摘要」后走 POST /{chapter_id}/writing-context/summarize，
    生成结果存 AnalysisResult 表，这里只读取已生成的摘要。
    """
    from app.services.writing_context import (
        annotate_foreshadowing_age,
        collect_recent_chapters,
        pick_current_characters,
    )

    # 最近3章（按章节号升序取当前章之前的）
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == chapter.story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    recent = collect_recent_chapters(chapter.chapter_number or 0, chapters)

    # 已生成的章节摘要（analysis_type=chapter_summary，按章节号索引）
    from app.models.analysis_result import AnalysisResult

    summaries: dict[int, str] = {}
    summary_records = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == chapter.story_id,
            AnalysisResult.analysis_type == "chapter_summary",
            AnalysisResult.chapter_id.isnot(None),
        )
        .all()
    )
    for rec in summary_records:
        if rec.chapter_id is not None and rec.summary:
            summaries[rec.chapter_id] = rec.summary

    # 把已生成摘要挂到对应章节（按 chapter_number 反查 chapter_id）
    chapter_id_by_number = {c.chapter_number: c.id for c in chapters}
    for r in recent:
        cid = chapter_id_by_number.get(r["chapter_number"])
        if cid is not None and cid in summaries:
            r["summary"] = summaries[cid]

    # 图谱数据（world_state 带 60s 缓存，避免每次切章重复检索）
    state = await get_story_world_state(chapter.story_id)
    characters = pick_current_characters(chapter.novel_content, state.get("characters") or [])
    foreshadowing = annotate_foreshadowing_age(
        state.get("foreshadowing") or [],
        chapter.chapter_number or 0,
    )

    return WritingContextResponse(
        chapter_id=chapter.id,
        chapter_title=chapter.title or f"第{chapter.chapter_number}章",
        recent_chapters=[RecentChapterOut(**r) for r in recent],
        current_characters=[CurrentCharacterOut(**c) for c in characters],
        pending_foreshadowing=[PendingForeshadowingOut(**f) for f in foreshadowing],
    )


class SummarizeRecentRequest(BaseModel):
    """按需生成最近章节摘要。用户二次确认后才调用（会消耗 LLM token）。"""
    chapter_ids: list[int] = Field(..., min_length=1, max_length=3, description="要生成摘要的章节 ID 列表（最近章节）")


class SummarizeRecentResponse(BaseModel):
    summaries: list[RecentChapterOut] = Field(default_factory=list)


@chapter_router.post("/{chapter_id}/writing-context/summarize", response_model=SummarizeRecentResponse)
async def summarize_recent_chapters(
    body: SummarizeRecentRequest,
    chapter: Chapter = Depends(get_owned_chapter),
    cfg: TextModelConfig = Depends(get_text_config),
    db: Session = Depends(get_db),
):
    """按需生成最近章节的 LLM 摘要，存入 AnalysisResult 表复用。

    仅当用户主动点击「生成摘要」时调用（成本透明，不自动跑）。
    摘要缓存：同一章节已生成过则直接复用，不重复消耗 token。
    """
    from app.models.analysis_result import AnalysisResult
    from app.services.text_model import complete_chat

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == chapter.story_id, Chapter.id.in_(body.chapter_ids))
        .order_by(Chapter.chapter_number)
        .all()
    )
    if not chapters:
        from app.exceptions import BadRequest
        raise BadRequest("未找到指定章节")

    results: list[RecentChapterOut] = []
    for ch in chapters:
        # 已生成过 → 直接复用
        existing = (
            db.query(AnalysisResult)
            .filter(
                AnalysisResult.story_id == chapter.story_id,
                AnalysisResult.chapter_id == ch.id,
                AnalysisResult.analysis_type == "chapter_summary",
            )
            .first()
        )
        if existing and existing.summary:
            results.append(
                RecentChapterOut(
                    chapter_number=ch.chapter_number,
                    title=ch.title or f"第{ch.chapter_number}章",
                    word_count=len(_strip_html(ch.novel_content or "")),
                    summary=existing.summary,
                )
            )
            continue

        # 生成摘要：每章一次小调用（正文截断到 3000 字控制成本）
        plain = _strip_html(ch.novel_content or "")
        content = plain[:3000]
        prompt = (
            "请用 2-3 句话概括以下小说章节发生了什么，"
            "包括：主要事件、涉及角色、留下的悬念。"
            "直接输出摘要内容，不要任何前缀。\n\n"
            f"章节标题：{ch.title or f'第{ch.chapter_number}章'}\n\n"
            f"章节正文：\n{content}"
        )
        try:
            summary = await complete_chat(
                [
                    {"role": "system", "content": "你是资深小说编辑，擅长写简洁有信息量的章节摘要。"},
                    {"role": "user", "content": prompt},
                ],
                cfg,
                timeout=60,
                max_tokens=300,
            )
            summary = (summary or "").strip()
        except Exception as exc:
            logger.warning("章节摘要生成失败 chapter_id=%s: %s", ch.id, exc)
            summary = ""

        if summary:
            # 落库复用
            db.add(
                AnalysisResult(
                    story_id=chapter.story_id,
                    chapter_id=ch.id,
                    analysis_type="chapter_summary",
                    summary=summary[:1000],
                    findings_count=0,
                )
            )
        db.commit()
        results.append(
            RecentChapterOut(
                chapter_number=ch.chapter_number,
                title=ch.title or f"第{ch.chapter_number}章",
                word_count=len(plain),
                summary=summary,
            )
        )

    return SummarizeRecentResponse(summaries=results)


# ─── 角色现状快照 ────────────────────────────────────
class CharacterSnapshotResponse(BaseModel):
    name: str
    last_chapter: int | None = None
    last_appearance: str = ""
    relationships: list[dict] = Field(default_factory=list)
    key_events: list[str] = Field(default_factory=list)
    pending_foreshadowing: list[str] = Field(default_factory=list)


@router.get("/{story_id}/character-snapshot", response_model=CharacterSnapshotResponse)
async def character_snapshot(
    story: Story = Depends(get_owned_story),
    name: str = Query(..., min_length=1, max_length=60, description="角色名"),
    db: Session = Depends(get_db),
):
    """角色现状快照：最后一次出场章节 + 上下文 + 关系 + 关键事件 + 相关伏笔。

    数据全部来自图谱检索（semantic search）+ 章节正文匹配，不消耗额外 LLM。
    """
    from app.services.novel_graph_service import (
        get_character_relationships,
        search_graph,
    )

    # 归一化角色名（去首尾空白），避免 " 林晓 " 这类输入查不到
    name = name.strip()
    if not name:
        from app.exceptions import BadRequest
        raise BadRequest("角色名不能为空")

    # 最后一次出场：倒序找角色名
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number.desc())
        .all()
    )
    last_chapter: int | None = None
    last_appearance = ""
    for ch in chapters:
        plain = _strip_html(ch.novel_content or "")
        if name in plain:
            last_chapter = ch.chapter_number
            idx = plain.find(name)
            if idx != -1:
                start = max(0, idx - 60)
                last_appearance = plain[start:idx + len(name) + 60].replace("\n", " ")
            break

    relationships = await get_character_relationships(story.id, name)
    events_search = await search_graph(story.id, f"{name} 事件 经历 遭遇", num_results=10)
    key_events = [e.get("fact", "") for e in events_search.get("edges", []) if e.get("fact")][:5]

    fs_search = await search_graph(story.id, f"{name} 伏笔 秘密 悬念", num_results=10)
    pending = [e.get("fact", "") for e in fs_search.get("edges", []) if e.get("fact")][:3]

    return CharacterSnapshotResponse(
        name=name,
        last_chapter=last_chapter,
        last_appearance=last_appearance,
        relationships=relationships[:10],
        key_events=key_events,
        pending_foreshadowing=pending,
    )


class CharacterPresenceItem(BaseModel):
    name: str
    last_chapter: int | None = None


class CharacterPresenceResponse(BaseModel):
    characters: list[CharacterPresenceItem]
    current_chapter: int | None = None


@router.get("/{story_id}/character-presence", response_model=CharacterPresenceResponse)
async def character_presence(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """批量返回角色出场信息：每个角色最后一次出场的章节号。

    用于分析页面的「角色消失预警」：某角色上次出场是几章前。
    一次查询所有章节正文 + 内存匹配角色名，避免 N 次 character-snapshot 调用。
    """
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number.desc())
        .all()
    )
    # 预处理章节正文（倒序），后续在内存中匹配角色名
    chapter_texts = [
        (ch.chapter_number, _strip_html(ch.novel_content or ""))
        for ch in chapters
    ]
    current_chapter = chapters[0].chapter_number if chapters else None

    characters = await get_all_characters(story.id)
    result: list[CharacterPresenceItem] = []
    for char in characters:
        name = char.get("name", "")
        if not name or len(name) < 2:
            continue
        last_chapter: int | None = None
        for chapter_num, text in chapter_texts:
            if name in text:
                last_chapter = chapter_num
                break
        result.append(CharacterPresenceItem(name=name, last_chapter=last_chapter))

    return CharacterPresenceResponse(characters=result, current_chapter=current_chapter)


# ─── 一致性检查 ───────────────────────────────────
class ConsistencyFinding(BaseModel):
    sentence: str
    issue: str
    severity: str  # "high" | "medium" | "low"
    evidence: str = ""


class ConsistencyResponse(BaseModel):
    findings: list[ConsistencyFinding] = Field(default_factory=list)
    chapter_id: int
    chapter_title: str = ""
    has_world_state: bool = False
    can_check: bool = True
    skipped_reason: str | None = None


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
        or (state.get("conflicts") or [])
        or (state.get("recent_events") or [])
    )
    chapter_text = _strip_html(chapter.novel_content or "")
    chapter_title = chapter.title or f"第{chapter.chapter_number}章"

    if len(chapter_text) < MIN_CHECK_CHARS:
        return ConsistencyResponse(
            chapter_id=chapter.id,
            chapter_title=chapter_title,
            has_world_state=has_world_state,
            can_check=False,
            skipped_reason=f"正文至少需要 {MIN_CHECK_CHARS} 字，才能进行有效检查。",
        )

    if not has_world_state:
        return ConsistencyResponse(
            chapter_id=chapter.id,
            chapter_title=chapter_title,
            has_world_state=False,
            can_check=False,
            skipped_reason="请先同步作品记忆，整理角色、伏笔和关键事件。",
        )

    try:
        findings = await check_chapter_consistency(chapter.novel_content or "", state, cfg)
    except ConsistencyParseError as exc:
        raise UpstreamError("模型没有返回可验证的检查结果，请重试。") from exc

    _save_consistency_result(db, chapter, findings, has_world_state)
    return ConsistencyResponse(
        findings=[ConsistencyFinding(**f) for f in findings],
        chapter_id=chapter.id,
        chapter_title=chapter_title,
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

    payload = _json.dumps(findings, ensure_ascii=False)
    latest = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == chapter.story_id,
            AnalysisResult.chapter_id == chapter.id,
            AnalysisResult.analysis_type == "consistency",
        )
        .order_by(AnalysisResult.created_at.desc())
        .first()
    )
    if latest and latest.payload == payload:
        return

    record = AnalysisResult(
        story_id=chapter.story_id,
        chapter_id=chapter.id,
        analysis_type="consistency",
        summary=summary,
        payload=payload,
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
