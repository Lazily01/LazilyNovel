"""
图像生成客户端（duojie API / OpenAI 图像 API 兼容）。

PR1 重构要点：
- 不在模块顶层调 logging.basicConfig（之前会污染全局）
- 配置从 settings 读，去除魔法数字
- 用户级 API Key 显式传入
- ref_image_paths 处理为 Path 列表
"""
from __future__ import annotations

import asyncio
import base64
import io
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image

from app.core.config import settings
from app.core.logging import get_logger
from app.core.storage import storage
from app.exceptions import MissingApiKey, UpstreamError
from app.services.paths import (
    chapter_image_relpath,
    to_db_image_path,
)
from app.services.prompts import REF_IMAGE_BLOCK, manga_style
from app.utils.images import normalize_remote_image, random_image_filename

logger = get_logger("services.image_model")


def _normalize_image_base_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    return re.sub(r"(?i)(/v1)+$", "/v1", base)


@dataclass(frozen=True, slots=True)
class ImageModelConfig:
    base_url: str
    model: str
    api_key: str
    size: str
    quality: str

    def __post_init__(self) -> None:
        if not self.api_key:
            raise MissingApiKey("图像模型")
        if not self.base_url:
            raise MissingApiKey("图像模型（缺 Base URL）")


def build_image_config(
    *,
    api_key: str,
    base_url: str,
    model: str,
    quality: str | None = None,
    size: str | None = None,
) -> ImageModelConfig:
    """构造图像模型配置。size/quality 是 UI 偏好，运行时再覆盖。"""
    key = (api_key or "").strip()
    if not key:
        raise MissingApiKey("图像模型")

    return ImageModelConfig(
        base_url=_normalize_image_base_url(base_url),
        model=(model or settings.image_model).strip(),
        api_key=key,
        size=(size or settings.image_size).strip(),
        quality=(quality or settings.image_quality).strip(),
    )


def _auth_headers(cfg: ImageModelConfig, *, json_content: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {cfg.api_key}"}
    if json_content:
        headers["Content-Type"] = "application/json"
    return headers


def _build_full_prompt(
    *,
    scene_prompt: str,
    image_number: int,
    all_scenes: list[str] | None,
    character_profiles: str,
    color_mode: str,
    use_ref: bool,
) -> str:
    total = len(all_scenes) if all_scenes else 1
    char_block = ""
    if character_profiles and not use_ref:
        char_block = f"【角色外貌设定（每张图必须严格遵守）】\n{character_profiles}\n\n"
    ref_block = REF_IMAGE_BLOCK if use_ref else ""
    style = manga_style(color_mode)

    if all_scenes:
        script_context = "\n".join(f"第{i+1}页：{s}" for i, s in enumerate(all_scenes))
        return (
            f"{ref_block}{char_block}"
            f"你正在绘制一部日式漫画的第{image_number}页（共{total}页）。\n"
            f"以下是完整的{total}页的分镜脚本，请保持人物外貌、服装、风格的一致性：\n\n"
            f"{script_context}\n\n"
            f"现在请绘制第{image_number}页：\n"
            f"{style}\n{scene_prompt}"
        )
    return f"{ref_block}{char_block}{style}\n{scene_prompt}"


def _load_ref_blobs(ref_paths: Iterable[Path]) -> list[tuple[str, bytes]]:
    """加载参考图，压缩到合理尺寸再上传。"""
    blobs: list[tuple[str, bytes]] = []
    max_side = settings.image_max_ref_side
    for idx, ref_path in enumerate(ref_paths, start=1):
        try:
            img = Image.open(ref_path)
            ratio = min(max_side / img.width, max_side / img.height)
            if ratio < 1:
                img = img.resize(
                    (int(img.width * ratio), int(img.height * ratio)),
                    Image.Resampling.LANCZOS,
                )
            buf = io.BytesIO()
            img.convert("RGBA").save(buf, format="PNG", optimize=True)
            blobs.append((f"ref{idx}.png", buf.getvalue()))
        except Exception as exc:
            logger.warning("Failed to load ref image %s: %s", ref_path, exc)
    return blobs


async def _heartbeat(label: str, start_ts: float, interval: int) -> None:
    try:
        while True:
            await asyncio.sleep(interval)
            waited = int(time.time() - start_ts)
            logger.info("[%s] 等待中... 已等待 %ss", label, waited)
    except asyncio.CancelledError:
        return


async def generate_manga_image(
    *,
    chapter_id: int,
    image_number: int,
    scene_prompt: str,
    all_scenes: list[str] | None,
    character_profiles: str,
    ref_image_paths: list[Path] | None,
    color_mode: str,
    cfg: ImageModelConfig,
) -> str:
    """
    生成单张漫画图。返回 DB 字段值（含 manga_outputs/ 前缀的相对路径）。
    """
    valid_refs = [p for p in (ref_image_paths or []) if p and p.exists()]
    use_ref = bool(valid_refs)
    progress_label = f"{image_number}"

    full_prompt = _build_full_prompt(
        scene_prompt=scene_prompt,
        image_number=image_number,
        all_scenes=all_scenes,
        character_profiles=character_profiles,
        color_mode=color_mode,
        use_ref=use_ref,
    )

    ref_blobs = _load_ref_blobs(valid_refs)

    last_err: Exception | None = None
    for attempt in range(1, settings.image_max_retries + 1):
        try:
            mode = f"edits({len(ref_blobs)}图)" if ref_blobs else "generations"
            logger.info(
                "[%s] 调用 Image API [%s] try=%s/%s model=%s size=%s quality=%s",
                progress_label,
                mode,
                attempt,
                settings.image_max_retries,
                cfg.model,
                cfg.size,
                cfg.quality,
            )
            t0 = time.time()
            heartbeat_task = asyncio.create_task(
                _heartbeat(progress_label, t0, settings.image_heartbeat_interval)
            )

            timeout = httpx.Timeout(
                connect=30,
                read=settings.image_request_timeout,
                write=120,
                pool=30,
            )
            limits = httpx.Limits(max_connections=1, max_keepalive_connections=0)
            try:
                async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:
                    if ref_blobs:
                        if len(ref_blobs) == 1:
                            files = [
                                ("image", (ref_blobs[0][0], io.BytesIO(ref_blobs[0][1]), "image/png"))
                            ]
                        else:
                            files = [
                                ("image[]", (name, io.BytesIO(blob), "image/png"))
                                for name, blob in ref_blobs
                            ]
                        resp = await client.post(
                            f"{cfg.base_url}/images/edits",
                            files=files,
                            data={
                                "model": cfg.model,
                                "prompt": full_prompt,
                                "size": cfg.size,
                                "quality": cfg.quality,
                            },
                            headers=_auth_headers(cfg),
                        )
                    else:
                        resp = await client.post(
                            f"{cfg.base_url}/images/generations",
                            json={
                                "model": cfg.model,
                                "prompt": full_prompt,
                                "size": cfg.size,
                                "quality": cfg.quality,
                            },
                            headers=_auth_headers(cfg, json_content=True),
                        )
                    resp.raise_for_status()
                    data = resp.json()
            finally:
                heartbeat_task.cancel()

            elapsed = time.time() - t0
            logger.info("[%s] API 返回成功 耗时=%.1fs", progress_label, elapsed)

            entry = data["data"][0]
            if entry.get("b64_json"):
                image_bytes = base64.b64decode(entry["b64_json"])
            elif entry.get("url"):
                logger.info("[%s] 收到 URL 下载中", progress_label)
                async with httpx.AsyncClient(timeout=120) as dl:
                    img_resp = await dl.get(entry["url"])
                    img_resp.raise_for_status()
                    image_bytes = img_resp.content
            else:
                raise UpstreamError("Image API returned neither b64_json nor url")

            image_bytes = normalize_remote_image(image_bytes)
            filename = random_image_filename(f"panel_{image_number:02d}")
            rel_path = chapter_image_relpath(chapter_id, filename)
            storage.write_bytes(rel_path, image_bytes)
            logger.info("[%s] 已保存 %s", progress_label, rel_path)
            return to_db_image_path(rel_path)

        except Exception as exc:
            last_err = exc
            logger.error("[%s] 尝试 %s 失败: %s", progress_label, attempt, exc)
            if attempt < settings.image_max_retries:
                await asyncio.sleep(settings.image_retry_delay_seconds)

    raise UpstreamError(
        f"第{image_number}张图片生成失败（已重试{settings.image_max_retries}次）: {last_err}"
    )
