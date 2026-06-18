"""动态生成 + 缓存 WebP 缩略图。"""
from __future__ import annotations

import contextlib
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from PIL import UnidentifiedImageError

from app.core.config import settings
from app.core.logging import get_logger
from app.core.storage import ALLOWED_IMAGE_SUFFIXES, storage
from app.exceptions import BadRequest, NotFound, UnsupportedMediaType
from app.services.paths import THUMBS_DIR, thumb_relpath
from app.utils.images import make_thumbnail_webp

logger = get_logger("routers.thumbnails")

router = APIRouter(tags=["thumbnails"])

CACHE_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable"}


def _nearest_thumbnail_width(w: int) -> int:
    widths = settings.thumbnail_widths_tuple
    if w <= widths[0]:
        return widths[0]
    if w >= widths[-1]:
        return widths[-1]
    return min(widths, key=lambda x: abs(x - w))


def _safe_source(rel_path: str) -> Path:
    rel = Path(rel_path)
    if rel.is_absolute() or any(p in ("", ".", "..") for p in rel.parts):
        raise BadRequest("Invalid image path")
    if rel.parts and rel.parts[0] == THUMBS_DIR:
        raise BadRequest("Invalid image path")
    if rel.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        raise UnsupportedMediaType("Unsupported image type")
    if not storage.exists(rel_path):
        raise NotFound("Image not found")
    return storage.resolve(rel_path)


@router.get("/static/manga/_thumb/{rel_path:path}", include_in_schema=False)
def manga_thumbnail(rel_path: str, w: int = 720):
    source = _safe_source(rel_path)
    width = _nearest_thumbnail_width(w)
    cache_rel = thumb_relpath(rel_path, width)

    if storage.exists(cache_rel):
        cache_path = storage.resolve(cache_rel)
        if cache_path.stat().st_mtime >= source.stat().st_mtime:
            return FileResponse(cache_path, media_type="image/webp", headers=CACHE_HEADERS)

    try:
        webp_bytes = make_thumbnail_webp(source, width)
        # 原子写
        cache_path = storage.resolve(cache_rel)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        tmp.write_bytes(webp_bytes)
        tmp.replace(cache_path)
    except UnidentifiedImageError as exc:
        raise UnsupportedMediaType("Unsupported image type") from exc
    except Exception as exc:
        logger.warning("Failed to create thumbnail for %s: %s", source, exc)
        with contextlib.suppress(Exception):
            if "tmp" in locals() and tmp.exists():
                tmp.unlink()
        return FileResponse(source, headers={"Cache-Control": "public, max-age=86400"})

    return FileResponse(cache_path, media_type="image/webp", headers=CACHE_HEADERS)
