"""
章节分析 API 路由：开写状态卡 + 角色快照。

短剧剧本转换和分镜脚本导出已拆到 routers/script.py。
"""
from __future__ import annotations

import asyncio
import hashlib
import html as _html
import re

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_chapter, get_owned_story, get_text_config
from shared.models.chapter import Chapter
from shared.models.story import Story
from app.services import memory_facts
from app.services.chapter_text import count_content_words
from app.services.text_model import TextModelConfig
from app.services.writing_context import html_to_plain

router = APIRouter(prefix="/api/stories", tags=["analysis"], dependencies=[Depends(get_current_user)])
chapter_router = APIRouter(prefix="/api/chapters", tags=["analysis"], dependencies=[Depends(get_current_user)])

logger = get_logger("routers.analysis")


def _strip_html(html: str) -> str:
    """把 ProseMirror HTML 转成纯文本，保留段落分隔。"""
    if not html:
        return ""
    # 段落标签换成换行
    text = re.sub(r"</p\s*>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?\s*>", "\n", text, flags=re.IGNORECASE)
    # 其余标签全删
    text = re.sub(r"<[^>]+>", "", text)
    # 解 HTML 实体
    text = _html.unescape(text)
    return text.strip()


# ─── 开写状态卡（写之前 30 秒该知道的全部） ──────────
class RecentChapterOut(BaseModel):
    chapter_number: int
    title: str
    word_count: int = 0
    summary: str = ""


class CharacterObservationOut(BaseModel):
    label: str
    evidence: str
    basis: str = "behavior"
    target: str | None = None
    author_note: str = ""


class CurrentCharacterOut(BaseModel):
    name: str
    summary: str = ""
    role_tag: str = "角色"
    display_summary: str = ""
    profile_tags: list[str] = Field(default_factory=list)
    emotions: list[CharacterObservationOut] = Field(default_factory=list)
    attitudes: list[CharacterObservationOut] = Field(default_factory=list)
    observations_known: bool = False
    observations_review_needed: bool = False
    is_local_unresolved: bool = False
    display_name: str = ""
    local_evidence: str = ""
    local_aliases: list[str] = Field(default_factory=list)
    author_settings: list[str] = Field(default_factory=list)
    state_source: str = "extraction"
    author_observation_corrected: bool = False
    author_observation_notes: list[str] = Field(default_factory=list)


class ChapterSceneOut(BaseModel):
    time: str = ""
    location: str = ""
    environment: str = ""
    time_evidence: str = ""
    location_evidence: str = ""
    environment_evidence: str = ""


class ChapterSettingOut(BaseModel):
    time: str = ""
    location: str = ""
    environment: str = ""
    source: str = "unsynced"
    scenes: list[ChapterSceneOut] = Field(default_factory=list)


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
    current_characters_known: bool = False
    presence_review_needed: bool = False
    pending_foreshadowing: list[PendingForeshadowingOut] = Field(default_factory=list)
    chapter_setting: ChapterSettingOut = Field(default_factory=ChapterSettingOut)
    source_digest: str = ""
    memory_status: str = "missing"
    semantic_review_counts: dict[str, int] = Field(default_factory=dict)


def _load_character_tags(story_id: int) -> dict[str, str]:
    from app.core.database import SessionLocal
    from app.services.story_service import get_story_bible
    from app.services.writing_context import character_role_tags

    with SessionLocal() as db:
        story = db.get(Story, story_id)
        return character_role_tags(story.character_profiles if story else "", get_story_bible(db, story_id) or {})


def _collect_writing_context(story_id: int, chapter_number: int) -> list[dict]:
    """取最近章节元信息，并挂上已生成的章节摘要。同步函数，只在 to_thread 里调用。"""
    from app.core.database import SessionLocal
    from app.models.analysis_result import AnalysisResult
    from app.services.writing_context import collect_recent_chapters

    with SessionLocal() as db:
        chapters = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id)
            .order_by(Chapter.chapter_number)
            .all()
        )
        recent = collect_recent_chapters(chapter_number, chapters)

        # 已生成的章节摘要（analysis_type=chapter_summary，按章节号索引）
        summaries: dict[int, str] = {}
        summary_records = (
            db.query(AnalysisResult)
            .filter(
                AnalysisResult.story_id == story_id,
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
    return recent


def _load_character_profile_tags(story_id: int) -> dict[str, list[str]]:
    from app.core.database import SessionLocal
    from app.services.writing_context import character_profile_tags
    with SessionLocal() as db:
        story = db.get(Story, story_id)
        return character_profile_tags(story.character_profiles if story else "")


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
        pick_current_characters,
        chapter_setting,
        chapter_character_observations,
        chapter_scene_settings,
    )

    # 全书章节 + 全书章节摘要两次全表读（都含正文/长文本）+ 匹配：切章时每章都打
    # 一次这个接口，同步读落在事件循环里就是「每次切章都卡一下」，放线程池。
    recent, role_tags = await asyncio.gather(
        asyncio.to_thread(_collect_writing_context, chapter.story_id, chapter.chapter_number or 0),
        asyncio.to_thread(_load_character_tags, chapter.story_id),
    )

    # 图谱数据（world_state 带 60s 缓存，避免每次切章重复检索）
    state = await memory_facts.get_story_world_state(
        chapter.story_id,
        chapter_end=chapter.chapter_number,
        include_planned_foreshadowing=False,
    )
    present_names = await memory_facts.get_explicit_chapter_presence(
        chapter.story_id, chapter.chapter_number or 0,
    )
    fact = await memory_facts.get_chapter_memory_fact(chapter.story_id, chapter.chapter_number or 0)
    observations = await memory_facts.get_chapter_observation_entries(
        chapter.story_id, chapter.chapter_number or 0, fact=fact,
        content=chapter.novel_content or "", chapter_id=chapter.id,
    )
    profile_tags = await asyncio.to_thread(_load_character_profile_tags, chapter.story_id)
    characters = [dict(character) for character in pick_current_characters(state.get("characters") or [], present_names)]
    for character in characters:
        character["role_tag"] = role_tags.get(character["name"], "角色")
        character["profile_tags"] = profile_tags.get(character["name"], [])
        character.update(observations.get(character["name"], {}))
        latest = (character.get("attributes") or {}).get("current_state") or ""
        character["display_summary"] = str(latest)[:120] + ("…" if len(str(latest)) > 120 else "")
    from app.services.writing_context import chapter_local_characters
    local_characters = chapter_local_characters(chapter.novel_content, fact)
    for local_character in local_characters:
        local_character.update(observations.get(local_character["name"], {}))
    characters.extend(local_characters)
    foreshadowing = annotate_foreshadowing_age(
        state.get("foreshadowing") or [],
        chapter.chapter_number or 0,
    )

    from app.services.memory_upgrade import classify_memory
    from collections import Counter
    current_digest = hashlib.sha256(html_to_plain(chapter.novel_content).encode()).hexdigest()
    return WritingContextResponse(
        chapter_id=chapter.id,
        chapter_title=chapter.title or f"第{chapter.chapter_number}章",
        recent_chapters=[RecentChapterOut(**r) for r in recent],
        current_characters=[CurrentCharacterOut(**c) for c in characters],
        current_characters_known=present_names is not None,
        presence_review_needed=bool(fact and fact.presence_review_needed),
        pending_foreshadowing=[PendingForeshadowingOut(**f) for f in foreshadowing],
        chapter_setting=ChapterSettingOut(**chapter_setting(chapter.novel_content, fact),
            scenes=[ChapterSceneOut(**scene) for scene in chapter_scene_settings(chapter.novel_content, fact)]),
        source_digest=current_digest,
        memory_status=classify_memory(fact.model_dump() if fact else None, current_digest, projected=True),
        semantic_review_counts=dict(Counter(item.verdict for item in fact.semantic_reviews or [])) if fact else {},
    )


@chapter_router.get("/{chapter_id}/extraction-diagnostics")
async def chapter_extraction_diagnostics(chapter: Chapter = Depends(get_owned_chapter)):
    from hashlib import sha256
    from src.db.chapter_fact_store import get_extraction_trace
    from app.services.writing_context import html_to_plain

    result = await get_extraction_trace(str(chapter.story_id), chapter.chapter_number or 0)
    if result is None:
        return {"chapter_id": chapter.id, "status": "not_recorded", "trace": None}
    current = sha256(html_to_plain(chapter.novel_content).encode()).hexdigest()
    matches = current == result["source_digest"] == result["trace"].get("source_sha256")
    return {"chapter_id": chapter.id, "status": "current" if matches else "source_changed",
            "trace": result["trace"]}


class SummarizeRecentRequest(BaseModel):
    """按需生成最近章节摘要。用户二次确认后才调用（会消耗 LLM token）。"""
    chapter_ids: list[int] = Field(..., min_length=1, max_length=3, description="要生成摘要的章节 ID 列表（最近章节）")


class SummarizeRecentResponse(BaseModel):
    summaries: list[RecentChapterOut] = Field(default_factory=list)


def _load_summarize_targets(story_id: int, chapter_ids: list[int]) -> list[dict]:
    """要生成摘要的章节：正文去标签并截到 3000 字，顺手带上已生成的摘要。

    同步函数，只在 to_thread 里调用——整章正文的读、去标签、数字数都在库里线程里做完，
    不让事件循环跟着正文长度一起卡。
    """
    from app.core.database import SessionLocal
    from app.models.analysis_result import AnalysisResult

    db = SessionLocal()
    try:
        chapters = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id, Chapter.id.in_(chapter_ids))
            .order_by(Chapter.chapter_number)
            .all()
        )
        if not chapters:
            return []

        # 同一章可能有多条摘要（历史重复生成）：取最早那条，与原 `.first()` 同口径
        cached: dict[int, str] = {}
        rows = (
            db.query(AnalysisResult)
            .filter(
                AnalysisResult.story_id == story_id,
                AnalysisResult.chapter_id.in_([ch.id for ch in chapters]),
                AnalysisResult.analysis_type == "chapter_summary",
            )
            .order_by(AnalysisResult.id)
            .all()
        )
        for row in rows:
            if row.summary:
                cached.setdefault(row.chapter_id, row.summary)

        return [
            {
                "id": ch.id,
                "chapter_number": ch.chapter_number,
                "title": ch.title or f"第{ch.chapter_number}章",
                "word_count": count_content_words(ch.novel_content),
                "content": _strip_html(ch.novel_content or "")[:3000],
                "cached_summary": cached.get(ch.id),
            }
            for ch in chapters
        ]
    finally:
        db.close()


def _save_chapter_summary(story_id: int, chapter_id: int, summary: str) -> None:
    """摘要落库复用。同步函数，只在 to_thread 里调用。"""
    from app.core.database import SessionLocal
    from app.models.analysis_result import AnalysisResult

    db = SessionLocal()
    try:
        db.add(
            AnalysisResult(
                story_id=story_id,
                chapter_id=chapter_id,
                analysis_type="chapter_summary",
                summary=summary[:1000],
                findings_count=0,
            )
        )
        db.commit()
    finally:
        db.close()


@chapter_router.post("/{chapter_id}/writing-context/summarize", response_model=SummarizeRecentResponse)
async def summarize_recent_chapters(
    body: SummarizeRecentRequest,
    chapter: Chapter = Depends(get_owned_chapter),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """按需生成最近章节的 LLM 摘要，存入 AnalysisResult 表复用。

    仅当用户主动点击「生成摘要」时调用（成本透明，不自动跑）。
    摘要缓存：同一章节已生成过则直接复用，不重复消耗 token。
    """
    from app.services.text_model import complete_chat

    targets = await asyncio.to_thread(_load_summarize_targets, chapter.story_id, body.chapter_ids)
    if not targets:
        from app.exceptions import BadRequest
        raise BadRequest("未找到指定章节")

    results: list[RecentChapterOut] = []
    for target in targets:
        # 已生成过 → 直接复用
        summary = target["cached_summary"]
        if summary is None:
            # 生成摘要：每章一次小调用（正文截断到 3000 字控制成本）
            prompt = (
                "请用 2-3 句话概括以下小说章节发生了什么，"
                "包括：主要事件、涉及角色、留下的悬念。"
                "直接输出摘要内容，不要任何前缀。\n\n"
                f"章节标题：{target['title']}\n\n"
                f"章节正文：\n{target['content']}"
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
                logger.warning("章节摘要生成失败 chapter_id=%s: %s", target["id"], exc)
                summary = ""

            if summary:
                # 落库复用
                await asyncio.to_thread(
                    _save_chapter_summary, chapter.story_id, target["id"], summary
                )

        results.append(
            RecentChapterOut(
                chapter_number=target["chapter_number"],
                title=target["title"],
                word_count=target["word_count"],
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
    author_settings: list[str] = Field(default_factory=list)
    author_current_state: str = ""
    chapter_observations: dict = Field(default_factory=dict)
    chapter_end: int | None = None


def _match_character_presence(
    story_id: int, characters: list[dict],
) -> tuple[list[dict], int | None]:
    """每个角色最后一次出场的章节号。同步函数，只在 to_thread 里调用。"""
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        chapters = (
            db.query(Chapter)
            .filter(Chapter.story_id == story_id)
            .order_by(Chapter.chapter_number.desc())
            .all()
        )
        # 预处理章节正文（倒序），后续在内存中匹配角色名
        chapter_texts = [
            (ch.chapter_number, _strip_html(ch.novel_content or ""))
            for ch in chapters
        ]
        current_chapter = chapters[0].chapter_number if chapters else None

    result: list[dict] = []
    for char in characters:
        name = char.get("name", "")
        if not name or len(name) < 2:
            continue
        last_chapter: int | None = None
        for chapter_num, text in chapter_texts:
            if name in text:
                last_chapter = chapter_num
                break
        result.append({"name": name, "last_chapter": last_chapter})
    return result, current_chapter


@router.get("/{story_id}/character-snapshot", response_model=CharacterSnapshotResponse, response_model_exclude_unset=True)
async def character_snapshot(
    story: Story = Depends(get_owned_story),
    name: str = Query(..., min_length=1, max_length=60, description="角色名"),
    db: Session = Depends(get_db),
    chapter: int | None = Query(default=None, ge=1),
):
    """角色现状快照：最后一次出场章节 + 上下文 + 关系 + 关键事件 + 相关伏笔。

    按已同步事实的类型读取，不消耗额外 LLM。
    """
    # 归一化角色名（去首尾空白），避免 " 林晓 " 这类输入查不到
    name = name.strip()
    if not name:
        from app.exceptions import BadRequest
        raise BadRequest("角色名不能为空")

    return CharacterSnapshotResponse(**await memory_facts.get_character_snapshot(story.id, name,
        **({"chapter_end": chapter} if isinstance(chapter, int) else {})))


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
    characters = await memory_facts.get_all_characters(story.id)
    # 全书正文 strip + 角色×章节交叉匹配（N 角色 × M 章在 MB 级文本上扫）→ 线程池
    result, current_chapter = await asyncio.to_thread(
        _match_character_presence, story.id, characters
    )
    return CharacterPresenceResponse(characters=result, current_chapter=current_chapter)
