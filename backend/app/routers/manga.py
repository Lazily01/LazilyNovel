"""漫画分镜 + 图像生成路由。"""
from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.storage import storage
from app.deps import (
    get_current_user,
    get_db,
    get_image_config,
    get_owned_chapter,
    get_text_config,
)
from app.exceptions import BadRequest, UpstreamError
from shared.models.chapter import Chapter
from app.models.manga import MangaImage
from shared.models.user import User
from app.routers._sse import sse_response
from app.schemas.ai import MangaScenesIn, RegenerateImageIn
from app.services import story_service
from app.services.image_model import ImageModelConfig, generate_manga_image
from app.services.manga_jobs import MangaJobInput, start_or_attach_job, stream_job
from app.services.paths import from_db_image_path
from app.services.text_model import TextModelConfig, split_scenes
from app.utils.scenes import parse_scenes_text, serialize_scenes

logger = get_logger("routers.manga")

router = APIRouter(prefix="/api/chapters", tags=["manga"], dependencies=[Depends(get_current_user)])


DEFAULT_IMAGE_COUNT = 10
ALLOWED_IMAGE_COUNTS = [4, 6, 8, 10, 12, 15, 20]


def _effective_image_count(chapter: Chapter) -> int:
    return chapter.image_count if chapter.image_count in ALLOWED_IMAGE_COUNTS else DEFAULT_IMAGE_COUNT


def _load_scenes(chapter: Chapter) -> list[str]:
    return parse_scenes_text(chapter.scenes_text)


def _save_scenes(chapter: Chapter, scenes: list[str]) -> None:
    chapter.scenes_text = serialize_scenes(scenes)


# 分镜提取的输入源：正文优先，chat 模式章节回退到对话记录。
# 两轨数据模型（novel_content / messages）都来自历史形态，分镜必须兼容两轨。
MAX_SCENE_SOURCE_CHARS = 12000


def _chapter_source_text(chapter: Chapter) -> str:
    from app.services.script_service import html_to_plain

    text = html_to_plain(chapter.novel_content or "").strip()
    if text:
        return text
    if chapter.messages:
        text = "\n".join(
            m.content for m in chapter.messages
            if m.content and m.role != "system"
        ).strip()
    return text


# ─── 生成分镜 ─────────────────────────────────────
@router.post("/{chapter_id}/generate-scenes")
async def generate_scenes(
    request: Request,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    cfg: TextModelConfig = Depends(get_text_config),
):
    source_text = _chapter_source_text(chapter)
    if not source_text:
        raise BadRequest("这一章还没有正文：先去写作页写内容，或导入章节后再来提取分镜")

    image_count = _effective_image_count(chapter)
    chapter_text = source_text[:MAX_SCENE_SOURCE_CHARS]

    task = asyncio.create_task(
        split_scenes(
            chapter_text,
            cfg,
            character_profiles=story_service.load_characters(chapter),
            page_count=image_count,
        )
    )
    try:
        while not task.done():
            if await request.is_disconnected():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                return {"cancelled": True}
            await asyncio.sleep(0.25)
        scenes = await task
    except asyncio.CancelledError:
        return {"cancelled": True}
    except UpstreamError:
        raise
    except Exception as exc:
        logger.warning("scene split failed chapter=%s: %s", chapter.id, exc)
        raise UpstreamError("AI 返回的分镜格式无效，请重试") from exc

    _save_scenes(chapter, scenes)
    db.commit()
    return {"scenes": scenes}


@router.get("/{chapter_id}/scenes")
def get_scenes(chapter: Chapter = Depends(get_owned_chapter)):
    return {"scenes": _load_scenes(chapter)}


@router.put("/{chapter_id}/scenes")
def update_scenes(
    payload: MangaScenesIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
):
    scenes = payload.scenes
    image_count = _effective_image_count(chapter)
    if len(scenes) != image_count or not all(s.strip() for s in scenes):
        raise BadRequest(f"需要恰好 {image_count} 个非空分镜")
    _save_scenes(chapter, scenes)
    db.commit()
    return {"ok": True}


# ─── 漫画生成 SSE ─────────────────────────────────
@router.post("/{chapter_id}/generate-manga-stream")
async def generate_manga_stream(
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    image_cfg: ImageModelConfig = Depends(get_image_config),
):
    image_count = _effective_image_count(chapter)
    scenes = _load_scenes(chapter)
    if not scenes:
        raise BadRequest("还没有分镜，先生成分镜再画图")
    if len(scenes) != image_count:
        raise BadRequest(f"需要 {image_count} 个分镜，当前 {len(scenes)} 个")

    payload = MangaJobInput(
        chapter_id=chapter.id,
        user_id=chapter.user_id,
        scenes=scenes,
        color_mode=chapter.color_mode if chapter.color_mode in ("bw", "color") else "bw",
        quality=image_cfg.quality,
        character_profiles=story_service.load_characters(chapter),
        ref_image_paths=story_service.load_effective_ref_paths(chapter),
        image_cfg=image_cfg,
    )
    await start_or_attach_job(payload, db)

    chapter_id = chapter.id

    async def gen():
        async for ev in stream_job(chapter_id, db):
            yield ev

    return sse_response(gen(), ping=10)


# ─── 单张重绘 ─────────────────────────────────────
@router.post("/{chapter_id}/regenerate-image/{image_number}")
async def regenerate_image(
    image_number: int,
    payload: RegenerateImageIn,
    chapter: Chapter = Depends(get_owned_chapter),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    image_cfg: ImageModelConfig = Depends(get_image_config),
):
    image_count = _effective_image_count(chapter)
    if image_number < 1 or image_number > image_count:
        raise BadRequest(f"image_number 必须在 1-{image_count} 之间")

    prompt = payload.prompt.strip()
    if not prompt:
        raise BadRequest("请填写画面描述")

    all_scenes = _load_scenes(chapter)
    if len(all_scenes) == image_count:
        all_scenes[image_number - 1] = prompt
        _save_scenes(chapter, all_scenes)
    else:
        all_scenes = None

    old_img = (
        db.query(MangaImage)
        .filter(MangaImage.chapter_id == chapter.id, MangaImage.image_number == image_number)
        .first()
    )
    old_rel = from_db_image_path(old_img.image_path) if old_img else None

    image_path = await generate_manga_image(
        chapter_id=chapter.id,
        image_number=image_number,
        scene_prompt=prompt,
        all_scenes=all_scenes,
        character_profiles=story_service.load_characters(chapter),
        ref_image_paths=story_service.load_effective_ref_paths(chapter),
        color_mode=chapter.color_mode or "bw",
        cfg=image_cfg,
    )

    if old_img:
        old_img.image_path = image_path
        old_img.prompt = prompt
        manga = old_img
    else:
        manga = MangaImage(
            user_id=user.id,
            chapter_id=chapter.id,
            image_number=image_number,
            image_path=image_path,
            prompt=prompt,
        )
        db.add(manga)
    db.commit()
    db.refresh(manga)

    if old_rel and old_rel != from_db_image_path(image_path):
        storage.delete(old_rel)

    return {
        "id": manga.id,
        "image_number": image_number,
        "image_path": image_path,
        "prompt": prompt,
    }
