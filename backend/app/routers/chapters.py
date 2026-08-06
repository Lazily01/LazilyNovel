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
    ChapterUpdate,
)
from app.services import story_service

logger = get_logger("routers.chapters")

router = APIRouter(prefix="/api", tags=["chapters"], dependencies=[Depends(get_current_user)])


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

    chapter.novel_content = novel_content
    if payload.title is not None:
        chapter.title = payload.title
    if not chapter.content_source:
        chapter.content_source = "manual"

    # 版本历史：每次保存前自动创建一个快照（保存旧版本）
    if old_text.strip() and old_text != new_text:
        db.add(ChapterRevision(
            chapter_id=chapter.id,
            novel_content=chapter.novel_content,  # 保存旧内容
            word_count=len(old_text.replace(" ", "").replace("\n", "")),
        ))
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

    # 增量图谱更新：后台将章节新内容灌入 Graphiti
    import asyncio
    # 请求内先提取纯值：session 关闭后 chapter 会 detach，后台任务不能再访问 ORM 属性
    bg_story_id = chapter.story_id
    bg_chapter_title = chapter.title or f"第{chapter.chapter_number}章"
    bg_chapter_id = chapter.id
    # index 必须用真实章节号（-1 因为 episode 名是「第{idx+1}章」）：
    # 之前写死 0 导致增量更新的 episode 名全是「第1章」，与全量同步
    # 的命名不一致，无法跨模式对齐。
    bg_chapter_index = max(0, chapter.chapter_number - 1)

    async def _update_graph():
        try:
            from app.core.database import SessionLocal
            from app.services.novel_graph_service import (
                get_graphiti,
                ingest_chapters,
                should_skip_chapter_ingest,
            )
            content = re.sub(r"<[^>]+>", "", str(novel_content)).strip()
            if len(content) < 50:
                return
            # 幂等：内容未变（hash 相同）则跳过重灌，避免每次保存都重复灌入
            graphiti = await get_graphiti()
            episode_name = f"第{bg_chapter_index + 1}章 {bg_chapter_title}"
            if await should_skip_chapter_ingest(graphiti, bg_story_id, episode_name, content[:4000]):
                from app.core.logging import get_logger
                get_logger("chapters").info(
                    "增量图谱更新跳过（内容未变）chapter_id=%s", bg_chapter_id
                )
                return
            # 后台任务必须用自己的 session：请求结束后 get_db 的 session 已被关闭
            with SessionLocal() as bg_db:
                story = bg_db.query(Story).filter(Story.id == bg_story_id).first()
                await ingest_chapters(
                    bg_story_id,
                    [{"index": bg_chapter_index, "title": bg_chapter_title, "content": content[:8000]}],
                    genre=story.genre if story else "",
                    era=story.era if story else "",
                    description=story.description if story else "",
                )
            from app.core.logging import get_logger
            get_logger("chapters").info("增量图谱更新完成 chapter_id=%s", bg_chapter_id)
        except Exception:
            from app.core.logging import get_logger
            get_logger("chapters").warning("增量图谱更新失败 chapter_id=%s", bg_chapter_id, exc_info=True)

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_update_graph())
    except RuntimeError:
        logger.debug("事件循环不可用，跳过图谱后台更新")
        pass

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

    # 保存当前内容为快照
    old_content = chapter.novel_content
    if old_content and old_content.strip():
        import re as _re
        old_text = _re.sub(r"<[^>]+>", "", old_content)
        db.add(ChapterRevision(
            chapter_id=chapter.id,
            novel_content=old_content,
            word_count=len(old_text.replace(" ", "").replace("\n", "")),
        ))

    # 恢复
    chapter.novel_content = rev.novel_content
    db.commit()
    return {"ok": True, "restored_from": revision_id}
