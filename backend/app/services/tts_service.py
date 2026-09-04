"""TTS 多引擎适配层 — Edge TTS（免费）+ MiniMax（付费）。"""
from __future__ import annotations

import io
from dataclasses import dataclass

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError

logger = get_logger("services.tts")


@dataclass(frozen=True, slots=True)
class TTSConfig:
    """TTS 调用配置。"""
    engine: str = "edge"  # "edge" | "minimax"
    api_key: str = ""     # MiniMax 需要
    base_url: str = "https://api.minimax.chat"


# ─── Edge TTS 常用中文音色 ────────────────────────────
EDGE_VOICES = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓（女·温柔）", "gender": "female", "language": "zh-CN"},
    {"id": "zh-CN-YunxiNeural", "name": "云希（男·阳光）", "gender": "male", "language": "zh-CN"},
    {"id": "zh-CN-YunjianNeural", "name": "云健（男·沉稳）", "gender": "male", "language": "zh-CN"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊（女·活泼）", "gender": "female", "language": "zh-CN"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬（男·播音）", "gender": "male", "language": "zh-CN"},
    {"id": "zh-CN-XiaochenNeural", "name": "晓辰（女·知性）", "gender": "female", "language": "zh-CN"},
    {"id": "zh-CN-YunzeNeural", "name": "云泽（男·磁性）", "gender": "male", "language": "zh-CN"},
    {"id": "zh-CN-XiaohanNeural", "name": "晓涵（女·端庄）", "gender": "female", "language": "zh-CN"},
    {"id": "zh-CN-YunhaoNeural", "name": "云皓（男·少年）", "gender": "male", "language": "zh-CN"},
    {"id": "zh-CN-XiaomengNeural", "name": "晓梦（女·甜美）", "gender": "female", "language": "zh-CN"},
]

# ─── MiniMax 常用音色 ────────────────────────────────
MINIMAX_VOICES = [
    {"id": "female-shaonv", "name": "少女（女·清纯）", "gender": "female", "language": "zh-CN"},
    {"id": "female-yujie", "name": "御姐（女·成熟）", "gender": "female", "language": "zh-CN"},
    {"id": "female-chengshu", "name": "成熟女性", "gender": "female", "language": "zh-CN"},
    {"id": "male-qn-qingse", "name": "青涩青年", "gender": "male", "language": "zh-CN"},
    {"id": "male-qn-jingying", "name": "精英青年", "gender": "male", "language": "zh-CN"},
    {"id": "male-qn-badao", "name": "霸道青年", "gender": "male", "language": "zh-CN"},
    {"id": "presenter_male", "name": "男主持", "gender": "male", "language": "zh-CN"},
    {"id": "presenter_female", "name": "女主持", "gender": "female", "language": "zh-CN"},
]


async def list_voices(engine: str) -> list[dict]:
    """返回指定引擎的可用音色列表。"""
    if engine == "minimax":
        return MINIMAX_VOICES
    return EDGE_VOICES


async def synthesize(text: str, voice: str, cfg: TTSConfig) -> bytes:
    """统一 TTS 接口，返回 mp3 bytes。"""
    if not text.strip():
        return b""
    if cfg.engine == "minimax" and cfg.api_key:
        return await _minimax_tts(text, voice, cfg)
    return await _edge_tts(text, voice)


async def _edge_tts(text: str, voice: str) -> bytes:
    """使用 edge-tts 库合成语音（免费、无需 API key）。"""
    try:
        import edge_tts
    except ImportError:
        raise RuntimeError("edge-tts 未安装，请执行 pip install edge-tts")

    communicate = edge_tts.Communicate(text, voice)
    buffer = io.BytesIO()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            buffer.write(chunk["data"])
    return buffer.getvalue()


async def _minimax_tts(text: str, voice: str, cfg: TTSConfig) -> bytes:
    """使用 MiniMax T2A API 合成语音。"""
    import httpx

    url = f"{cfg.base_url.rstrip('/')}/v1/t2a_v2"
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "speech-02-hd",
        "text": text,
        "voice_setting": {
            "voice_id": voice,
            "speed": 1.0,
            "vol": 1.0,
            "pitch": 0,
        },
        "audio_setting": {
            "sample_rate": 32000,
            "bitrate": 128000,
            "format": "mp3",
        },
    }

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "")
        if "audio" in content_type or "octet-stream" in content_type:
            return resp.content
        # 某些情况下返回 JSON 包含 base64 音频
        import base64
        data = resp.json()
        if "data" in data and "audio" in data["data"]:
            return base64.b64decode(data["data"]["audio"])
        raise RuntimeError(f"MiniMax TTS 返回格式异常: {list(data.keys())}")
