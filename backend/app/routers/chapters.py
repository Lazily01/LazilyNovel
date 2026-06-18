"""章节 CRUD + 内容保存 + 排序。"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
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
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    body = await request.json()
    novel_content = body.get("novel_content")
    if novel_content is None:
        raise BadRequest("novel_content is required")
    chapter.novel_content = str(novel_content)
    if "title" in body and body["title"] is not None:
        chapter.title = str(body["title"])
    if not chapter.content_source:
        chapter.content_source = "manual"
    db.commit()

    # 增量图谱更新：后台将章节新内容灌入 Graphiti
    import asyncio
    async def _update_graph():
        try:
            from app.services.novel_graph_service import ingest_chapters
            content = re.sub(r"<[^>]+>", "", str(novel_content)).strip()
            if len(content) < 50:
                return
            story = db.query(Story).filter(Story.id == chapter.story_id).first()
            await ingest_chapters(
                chapter.story_id,
                [{"index": 0, "title": chapter.title or f"第{chapter.chapter_number}章", "content": content[:8000]}],
                genre=story.genre if story else "",
                era=story.era if story else "",
                description=story.description if story else "",
            )
            from app.core.logging import get_logger
            get_logger("chapters").info("增量图谱更新完成 chapter_id=%s", chapter.id)
        except Exception:
            from app.core.logging import get_logger
            get_logger("chapters").warning("增量图谱更新失败 chapter_id=%s", chapter.id, exc_info=True)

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
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    body = await request.json()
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
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    body = await request.json()
    mode = body.get("color_mode", "bw")
    if mode not in ("bw", "color"):
        raise BadRequest("color_mode must be 'bw' or 'color'")
    chapter.color_mode = mode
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
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    if chapter.images:
        raise Conflict("Cannot change image count after images have been created")
    body = await request.json()
    count = body.get("image_count", DEFAULT_IMAGE_COUNT)
    if count not in ALLOWED_IMAGE_COUNTS:
        raise BadRequest(f"image_count must be one of {ALLOWED_IMAGE_COUNTS}")
    chapter.image_count = count
    db.commit()
    return {"ok": True}
