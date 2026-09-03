"""TTS / 有声书路由。"""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.background import spawn
from app.core.config import settings
from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_story, get_text_config
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.models.user import User
from app.services.audiobook_service import generate_audiobook, split_dialogue
from app.services.script_service import html_to_plain
from app.services.text_model import TextModelConfig
from app.services.tts_service import TTSConfig, list_voices, synthesize

logger = get_logger("routers.audio")

story_router = APIRouter(prefix="/api/stories", tags=["audio"], dependencies=[Depends(get_current_user)])
router = APIRouter(prefix="/api", tags=["audio"], dependencies=[Depends(get_current_user)])

# 内存中追踪有声书任务状态（轻量方案，无需数据库）
_tasks: dict[str, dict] = {}


async def _delayed_cleanup(task_id: str, delay: float = 300.0) -> None:
    """L4：延迟清理已完成的任务状态，避免 _tasks 无限增长（音频文件本身仍在磁盘）。"""
    await asyncio.sleep(delay)
    _tasks.pop(task_id, None)


# ─── Schema ─────────────────────────────────────────
class AudiobookRequest(BaseModel):
    chapter_ids: list[int] = Field(..., min_length=1)
    engine: str = Field("edge", description="edge | minimax")
    voice_map: dict[str, str] = Field(default_factory=dict, description="角色名 → 音色 ID")
    narrator_voice: str = Field("zh-CN-YunyangNeural", description="旁白音色")


class AudiobookTaskResponse(BaseModel):
    task_id: str
    status: str  # pending | processing | completed | failed
    message: str = ""
    audio_url: str | None = None


class PreviewRequest(BaseModel):
    text: str = Field(..., max_length=500)
    voice: str
    engine: str = "edge"


# ─── 路由 ───────────────────────────────────────────
@router.get("/tts/voices")
async def get_voices(engine: str = Query("edge")):
    """获取指定引擎的可用音色列表。"""
    voices = await list_voices(engine)
    return {"voices": voices, "engine": engine}


@router.post("/tts/preview")
async def preview_tts(body: PreviewRequest):
    """试听单段 TTS（返回 mp3 文件）。"""
    cfg = TTSConfig(
        engine=body.engine,
        api_key=settings.minimax_api_key.get_secret_value(),
        base_url=settings.minimax_base_url,
    )
    audio_bytes = await synthesize(body.text, body.voice, cfg)
    if not audio_bytes:
        from app.exceptions import BadRequest
        raise BadRequest("TTS 合成失败")

    # 写入临时文件返回，响应发送后自动清理
    import tempfile
    tmp = Path(tempfile.mktemp(suffix=".mp3"))
    tmp.write_bytes(audio_bytes)
    return FileResponse(
        tmp,
        media_type="audio/mpeg",
        filename="preview.mp3",
        background=BackgroundTask(tmp.unlink, missing_ok=True),
    )


@story_router.post("/{story_id}/audiobook", response_model=AudiobookTaskResponse)
async def start_audiobook(
    body: AudiobookRequest,
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    cfg: TextModelConfig = Depends(get_text_config),
):
    """启动有声书生成（异步任务）。"""
    # 获取章节
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id, Chapter.id.in_(body.chapter_ids))
        .order_by(Chapter.chapter_number)
        .all()
    )
    if not chapters:
        from app.exceptions import BadRequest
        raise BadRequest("未找到指定章节")

    # 拼接正文
    text_parts = []
    for ch in chapters:
        plain = html_to_plain(ch.novel_content or "")
        if plain:
            text_parts.append(plain)
    full_text = "\n\n".join(text_parts)
    if not full_text.strip():
        from app.exceptions import BadRequest
        raise BadRequest("选中章节无正文内容")

    # 提取角色名（从角色设定或 voice_map）
    characters = list(body.voice_map.keys()) if body.voice_map else []

    task_id = str(uuid.uuid4())[:8]
    _tasks[task_id] = {"status": "processing", "message": "正在拆分对白…", "audio_url": None}

    tts_cfg = TTSConfig(
        engine=body.engine,
        api_key=settings.minimax_api_key.get_secret_value(),
        base_url=settings.minimax_base_url,
    )
    output_dir = Path(settings.audio_output_dir)
    output_path = output_dir / f"{story.id}_{task_id}.mp3"

    async def _run():
        try:
            # 1. 拆分对白
            segments = await split_dialogue(full_text, characters, cfg)
            _tasks[task_id]["message"] = f"正在合成语音（{len(segments)} 段）…"

            # 2. 生成有声书
            await generate_audiobook(
                segments,
                body.voice_map,
                body.narrator_voice,
                tts_cfg,
                output_path,
            )
            _tasks[task_id] = {
                "status": "completed",
                "message": "有声书生成完成",
                "audio_url": f"/api/audio/{output_path.name}",
            }
        except Exception as exc:
            logger.exception("有声书生成失败")
            _tasks[task_id] = {"status": "failed", "message": str(exc), "audio_url": None}
        finally:
            # L4：终态后延迟清理任务状态，避免 _tasks 无限增长
            spawn(_delayed_cleanup(task_id), name="audiobook-cleanup")

    spawn(_run(), name="audiobook-run")
    return AudiobookTaskResponse(task_id=task_id, status="processing", message="任务已启动")


@story_router.get("/{story_id}/audiobook/{task_id}", response_model=AudiobookTaskResponse)
async def get_audiobook_status(
    story_id: int,
    task_id: str,
    story: Story = Depends(get_owned_story),
):
    """查询有声书生成任务状态。"""
    task = _tasks.get(task_id)
    if not task:
        from app.exceptions import BadRequest
        raise BadRequest("任务不存在")
    return AudiobookTaskResponse(task_id=task_id, **task)


@router.get("/audio/{filename}")
def download_audio(filename: str):
    """下载/播放生成的音频文件。"""
    # 安全检查：防止路径穿越
    if ".." in filename or "/" in filename:
        from app.exceptions import BadRequest
        raise BadRequest("非法文件名")
    file_path = Path(settings.audio_output_dir) / filename
    if not file_path.exists():
        from app.exceptions import BadRequest
        raise BadRequest("文件不存在")
    return FileResponse(file_path, media_type="audio/mpeg", filename=filename)
