"""章节 CRUD + 内容保存 + 排序。"""
from __future__ import annotations

import datetime
import re

from fastapi import APIRouter, Depends
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.schemas.ai import ChapterContentIn, CharacterProfilesFreeFormIn, ColorModeIn, ImageCountIn
from app.utils.helpers import utc_now
from app.core.storage import storage
from app.deps import (
    get_current_user,
    get_db,
    get_owned_chapter,
    get_owned_story,
)
from app.exceptions import BadRequest, Conflict
from app.models.chapter import Chapter
from app.models.story import Story, Volume
from app.models.user import User
from app.models.writing_log import WritingLog
from app.models.chapter_revision import ChapterRevision
from app.schemas.chapter import (
    ChapterOut,
    ChapterReorderItem,
    ChapterReplaceIn,
    ChapterUpdate,
)
from app.services import story_service

logger = get_logger("routers.chapters")

router = APIRouter(prefix="/api", tags=["chapters"], dependencies=[Depends(get_current_user)])

# 版本历史策略：同一章相邻快照内容相同则跳过；同一章两次快照间隔小于该秒数则跳过；
# 每章最多保留 REVISION_KEEP_PER_CHAPTER 条，超出裁剪最旧的。
REVISION_MIN_INTERVAL_SECONDS = 30
REVISION_KEEP_PER_CHAPTER = 100


def _as_naive_utc(dt: datetime.datetime | None) -> datetime.datetime | None:
    """统一成 naive UTC：DateTime 列（无时区）读回的是 naive 时间，utc_now() 是 aware，
    直接相减会 TypeError；PostgreSQL/SQLite 两边的列类型也不一致，统一转换最稳。"""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def _snapshot_chapter_revision(
    db: Session,
    chapter_id: int,
    novel_content: str | None,
    plain_text: str,
) -> None:
    """为章节内容创建历史快照（保存旧内容用）。"""
    latest = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter_id)
        .order_by(ChapterRevision.id.desc())
        .first()
    )
    # 去重：与最新一条快照内容完全相同 → 不重复记录
    if latest is not None and latest.novel_content == novel_content:
        return
    # 限频：距上一条快照不足 REVISION_MIN_INTERVAL_SECONDS → 跳过，避免自动保存噪音刷屏
    if latest is not None and latest.created_at is not None:
        elapsed = (_as_naive_utc(utc_now()) - _as_naive_utc(latest.created_at)).total_seconds()
        if 0 <= elapsed < REVISION_MIN_INTERVAL_SECONDS:
            return

    db.add(ChapterRevision(
        chapter_id=chapter_id,
        novel_content=novel_content,
        word_count=len(plain_text.replace(" ", "").replace("\n", "")),
    ))
    db.flush()

    # 保留上限：超出部分删除最旧的
    stale_ids = [
        row[0]
        for row in db.query(ChapterRevision.id)
        .filter(ChapterRevision.chapter_id == chapter_id)
        .order_by(ChapterRevision.id.desc())
        .offset(REVISION_KEEP_PER_CHAPTER)
        .all()
    ]
    if stale_ids:
        db.query(ChapterRevision).filter(ChapterRevision.id.in_(stale_ids)).delete(
            synchronize_session=False
        )


@router.get("/stories/{story_id}/chapters", response_model=list[ChapterOut])
def list_chapters(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    return (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )


@router.get("/chapters/{chapter_id}", response_model=ChapterOut)
def get_chapter(chapter: Chapter = Depends(get_owned_chapter)):
    return chapter


@router.get("/stories/{story_id}/search")
def search_story_chapters(
    q: str,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """在作品全部章节中搜索关键词，返回命中章节与上下文片段。

    产品核心场景：写新章前搜旧章——找角色/事件/设定的出处。
    """
    from app.services.search_service import search_chapters

    return {"results": search_chapters(db, story.id, q, limit=20)}


@router.post("/stories/{story_id}/replace")
def replace_story_chapters(
    payload: ChapterReplaceIn,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """作品章节查找替换。

    mode='next'：替换第一处命中（逐条，配合前端「替换」按钮连点）；
    mode='all'：一键替换全书所有命中。替换前自动做版本快照，可回滚。
    """
    from app.services.search_service import replace_chapters

    if payload.mode not in ("next", "all"):
        raise BadRequest("mode must be 'next' or 'all'")

    result = replace_chapters(db, story.id, payload.q, payload.replacement, mode=payload.mode)

    changed = result.pop("changed", [])
    for item in changed:
        chapter = db.get(Chapter, item["chapter_id"])
        if chapter is None:
            continue
        old_content = chapter.novel_content
        old_text = re.sub(r"<[^>]+>", "", old_content or "")
        new_text = re.sub(r"<[^>]+>", "", item["novel_content"])
        if old_text.strip() and old_text != new_text:
            _snapshot_chapter_revision(db, chapter.id, old_content, old_text)
        chapter.novel_content = item["novel_content"]
        if not chapter.content_source:
            chapter.content_source = "manual"
    if changed:
        db.commit()

    return result


@router.post("/stories/{story_id}/chapters", response_model=ChapterOut)
def create_next_chapter(
    volume_id: int | None = None,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    target_volume = (
        db.get(Volume, volume_id)
        if volume_id
        else story_service.ensure_default_volume(db, story.id, user_id=story.user_id)
    )
    if not target_volume or target_volume.story_id != story.id:
        raise BadRequest("Volume not found in this story")

    last_error: Exception | None = None
    for _ in range(3):
        max_num = (
            db.query(Chapter.chapter_number)
            .filter(Chapter.story_id == story.id)
            .order_by(Chapter.chapter_number.desc())
            .first()
        )
        next_num = (max_num[0] + 1) if max_num else 1
        chapter = Chapter(
            user_id=story.user_id,
            story_id=story.id,
            volume_id=target_volume.id,
            chapter_number=next_num,
        )
        db.add(chapter)
        try:
            db.commit()
            db.refresh(chapter)
            return chapter
        except (IntegrityError, OperationalError) as exc:
            db.rollback()
            last_error = exc
            logger.warning("Retrying chapter creation: %s", exc)

    raise Conflict(f"Could not create next chapter due to database conflict: {last_error}")


@router.put("/chapters/{chapter_id}/content")
async def update_chapter_content(
    payload: ChapterContentIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    novel_content = payload.novel_content

    # 计算新增字符数（用于写作统计）
    old_text = re.sub(r"<[^>]+>", "", chapter.novel_content or "")
    new_text = re.sub(r"<[^>]+>", "", novel_content or "")
    delta_chars = max(0, len(new_text) - len(old_text))

    # 保存旧内容（用于版本历史快照）--必须在赋新值之前捕获
    old_novel_content = chapter.novel_content
    chapter.novel_content = novel_content
    if payload.title is not None:
        chapter.title = payload.title
    if not chapter.content_source:
        chapter.content_source = "manual"

    # 版本历史：每次保存前自动创建一个快照（保存旧版本）
    if old_text.strip() and old_text != new_text:
        _snapshot_chapter_revision(db, chapter.id, old_novel_content, old_text)
    db.commit()

    # 写作日志：记录当日新增字符数
    if delta_chars > 0 and user.id:
        today = datetime.date.today()
        log = (
            db.query(WritingLog)
            .filter(WritingLog.user_id == user.id, WritingLog.date == today)
            .first()
        )
        if log:
            log.chars_written += delta_chars
        else:
            db.add(WritingLog(user_id=user.id, date=today, chars_written=delta_chars))
        db.commit()

    # 写完一章 → 后台单章事实抽取（便宜模型，异步不阻塞；与蓝图滚动并行）
    if chapter.story_id and chapter.chapter_number:
        from app.services import memory_facts

        memory_facts.spawn_single_chapter_extraction(chapter.story_id, chapter.chapter_number)

    # utc_now() 返回 aware datetime，isoformat 自带 +00:00 后缀，无需手动拼 'Z'
    return {"ok": True, "saved_at": utc_now().isoformat()}


@router.patch("/chapters/{chapter_id}", response_model=ChapterOut)
def update_chapter_meta(
    body: ChapterUpdate,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    if body.title is not None:
        chapter.title = body.title
    if body.volume_id is not None:
        target = db.get(Volume, body.volume_id)
        if not target or target.story_id != chapter.story_id:
            raise BadRequest("Volume not found in this story")
        chapter.volume_id = body.volume_id
    db.commit()
    db.refresh(chapter)
    return chapter


@router.delete("/chapters/{chapter_id}")
def delete_chapter(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    chapter_id = chapter.id
    storage.delete_tree(f"chapter_{chapter_id}")
    db.delete(chapter)
    db.commit()
    return {"ok": True}


@router.post("/stories/{story_id}/chapters/reorder", response_model=list[ChapterOut])
def reorder_chapters(
    items: list[ChapterReorderItem],
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    story_service.reorder_chapters(
        db,
        story.id,
        [
            {"id": i.id, "volume_id": i.volume_id, "chapter_number": i.chapter_number}
            for i in items
        ],
    )
    return (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )


# ─── 章节级角色设定 ────────────────────────────────
@router.get("/chapters/{chapter_id}/characters")
def get_chapter_characters(chapter: Chapter = Depends(get_owned_chapter)):
    own_text = (chapter.character_profiles or "").strip()
    if own_text:
        return {"characters": own_text, "source": "chapter"}
    group = chapter.asset_group
    group_text = (group.character_profiles or "").strip() if group else ""
    if group_text:
        return {
            "characters": group_text,
            "source": "asset_group",
            "group_id": group.id,
            "group_name": group.name,
        }
    text = (chapter.story.character_profiles or "").strip() if chapter.story else ""
    return {"characters": text, "source": "story" if text else "none"}


@router.put("/chapters/{chapter_id}/characters")
async def save_chapter_characters(
    payload: CharacterProfilesFreeFormIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    # parse_character_profile 接受多形态（string / list / dict），用 model_dump 还原 dict
    body = payload.model_dump(exclude_none=True)
    chapter.character_profiles = story_service.parse_character_profile(
        body, max_chars=settings.max_character_profile_chars
    )
    db.commit()
    return {"ok": True}


@router.delete("/chapters/{chapter_id}/characters")
def reset_chapter_characters(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    chapter.character_profiles = None
    db.commit()
    return {"ok": True}


# ─── 颜色 / 图数 ──────────────────────────────────
@router.get("/chapters/{chapter_id}/color-mode")
def get_color_mode(chapter: Chapter = Depends(get_owned_chapter)):
    mode = chapter.color_mode if chapter.color_mode in ("bw", "color") else "bw"
    return {"color_mode": mode}


@router.put("/chapters/{chapter_id}/color-mode")
async def set_color_mode(
    payload: ColorModeIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    chapter.color_mode = payload.color_mode
    db.commit()
    return {"ok": True}


DEFAULT_IMAGE_COUNT = 10
ALLOWED_IMAGE_COUNTS = [4, 6, 8, 10, 12, 15, 20]


@router.get("/chapters/{chapter_id}/image-count")
def get_image_count(chapter: Chapter = Depends(get_owned_chapter)):
    count = (
        chapter.image_count
        if chapter.image_count in ALLOWED_IMAGE_COUNTS
        else DEFAULT_IMAGE_COUNT
    )
    return {"image_count": count}


@router.put("/chapters/{chapter_id}/image-count")
async def set_image_count(
    payload: ImageCountIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    if chapter.images:
        raise Conflict("Cannot change image count after images have been created")
    if payload.image_count not in ALLOWED_IMAGE_COUNTS:
        raise BadRequest(f"image_count must be one of {ALLOWED_IMAGE_COUNTS}")
    chapter.image_count = payload.image_count
    db.commit()
    return {"ok": True}


# ─── 版本历史 ────────────────────────────────────────
from pydantic import BaseModel as PydanticBaseModel


class RevisionOut(PydanticBaseModel):
    id: int
    word_count: int
    created_at: datetime.datetime

    class Config:
        from_attributes = True


class RevisionDetailOut(PydanticBaseModel):
    id: int
    novel_content: str | None
    word_count: int
    created_at: datetime.datetime

    class Config:
        from_attributes = True


@router.get("/chapters/{chapter_id}/revisions", response_model=list[RevisionOut])
def list_revisions(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """列出某章的所有历史版本（倒序，最新在前）。"""
    revs = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.created_at.desc())
        .limit(50)
        .all()
    )
    return revs


@router.get("/chapters/{chapter_id}/revisions/{revision_id}", response_model=RevisionDetailOut)
def get_revision(
    revision_id: int,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """获取某个版本的内容。"""
    rev = db.get(ChapterRevision, revision_id)
    if not rev or rev.chapter_id != chapter.id:
        from app.exceptions import NotFound
        raise NotFound("Revision not found")
    return rev


@router.post("/chapters/{chapter_id}/revisions/{revision_id}/restore")
def restore_revision(
    revision_id: int,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    """恢复到某个历史版本。会把当前内容先保存为一个新版本，再恢复。"""
    rev = db.get(ChapterRevision, revision_id)
    if not rev or rev.chapter_id != chapter.id:
        from app.exceptions import NotFound
        raise NotFound("Revision not found")

    old_content = chapter.novel_content
    # 当前内容与目标版本相同 → 无需恢复，也不产生多余快照
    if old_content != rev.novel_content:
        if old_content and old_content.strip():
            old_text = re.sub(r"<[^>]+>", "", old_content)
            _snapshot_chapter_revision(db, chapter.id, old_content, old_text)
        chapter.novel_content = rev.novel_content
        db.commit()

    return {"ok": True, "restored_from": rev.id}
