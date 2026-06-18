"""图片处理工具：上传校验、压缩、缩略图。"""
from __future__ import annotations

import base64
import binascii
import io
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import settings
from app.core.logging import get_logger
from app.core.storage import ALLOWED_IMAGE_SUFFIXES
from app.exceptions import BadRequest, PayloadTooLarge, UnsupportedMediaType

logger = get_logger("utils.images")


def decode_base64_png(b64: str | None, *, max_bytes: int | None = None) -> bytes:
    """
    解码 base64 → 校验 → 重编码为 PNG（去除 EXIF 等敏感信息）。
    """
    limit = max_bytes or settings.max_upload_bytes
    if not b64:
        raise BadRequest("No image provided")

    raw = b64
    if "," in raw and raw.lstrip().startswith("data:"):
        raw = raw.split(",", 1)[1]

    try:
        img_bytes = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BadRequest("Invalid base64 image data") from exc

    if len(img_bytes) > limit:
        raise PayloadTooLarge(
            f"Image is too large. Max {limit // (1024 * 1024)}MB"
        )

    try:
        with Image.open(io.BytesIO(img_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(img_bytes)) as img:
            output = io.BytesIO()
            img.convert("RGBA").save(output, format="PNG", optimize=True)
            png_bytes = output.getvalue()
    except UnidentifiedImageError as exc:
        raise BadRequest("Uploaded file is not a valid image") from exc

    if len(png_bytes) > limit:
        raise PayloadTooLarge(
            f"Image is too large after processing. Max {limit // (1024 * 1024)}MB"
        )
    return png_bytes


def normalize_remote_image(image_bytes: bytes) -> bytes:
    """生成端返回的图片：校验 → 重编码 PNG。"""
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(image_bytes)) as img:
            output = io.BytesIO()
            img.convert("RGBA").save(output, format="PNG", optimize=True)
            return output.getvalue()
    except Exception as exc:
        raise UnsupportedMediaType("Generated image is not a valid image") from exc


def downscale_for_reference(image_path: Path, max_side: int | None = None) -> bytes:
    """把参考图压到合理尺寸再发给图像 API（防止超大原图浪费 token）。"""
    side = max_side or settings.image_max_ref_side
    img = Image.open(image_path)
    ratio = min(side / img.width, side / img.height)
    if ratio < 1:
        img = img.resize(
            (int(img.width * ratio), int(img.height * ratio)),
            Image.Resampling.LANCZOS,
        )
    buf = io.BytesIO()
    img.convert("RGBA").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def make_thumbnail_webp(source: Path, target_width: int) -> bytes:
    """生成 WebP 缩略图。"""
    with Image.open(source) as img:
        img = ImageOps.exif_transpose(img)
        if img.width > target_width:
            ratio = target_width / img.width
            img = img.resize(
                (target_width, max(1, int(img.height * ratio))),
                Image.Resampling.LANCZOS,
            )
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        buf = io.BytesIO()
        img.save(buf, format="WEBP", quality=settings.thumbnail_quality, method=6)
        return buf.getvalue()


def is_safe_image_filename(filename: str) -> bool:
    """防止文件名注入。"""
    if "/" in filename or "\\" in filename or ".." in filename:
        return False
    if not filename or filename.startswith("."):
        return False
    return Path(filename).suffix.lower() in ALLOWED_IMAGE_SUFFIXES


def random_image_filename(prefix: str, suffix: str = ".png") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}{suffix}"
