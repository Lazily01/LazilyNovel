"""有声书生成服务 — 将章节正文拆分为角色对白段，逐段 TTS 合成后拼接。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.core.logging import get_logger
from app.services.text_model import TextModelConfig, complete_chat
from app.services.tts_service import TTSConfig, synthesize

logger = get_logger("services.audiobook")

_DIALOGUE_SPLIT_PROMPT = """请将以下小说正文拆分为有声书朗读段落。

【正文】
{text}

【角色列表】
{characters}

【输出要求】
严格按 JSON 数组格式输出（不要 markdown 代码块），每个元素：
{{"role": "旁白", "text": "..."}}  或  {{"role": "角色名", "text": "对白内容"}}

规则：
1. 叙述/描写/心理活动 → role 为 "旁白"
2. 直接引语（对话）→ role 为说话角色名
3. 每段 text 不超过 200 字（太长 TTS 效果差）
4. 保持原文顺序，不要遗漏内容
5. 对白中的「」"" 引号去掉，只保留纯文字"""


async def split_dialogue(
    text: str,
    characters: list[str],
    cfg: TextModelConfig,
) -> list[dict[str, str]]:
    """用 LLM 将正文拆分为 [{role, text}] 段落列表。"""
    if len(text) > 12000:
        text = text[:12000]

    char_str = "、".join(characters) if characters else "（未提供，请自行识别）"
    prompt = _DIALOGUE_SPLIT_PROMPT.format(text=text, characters=char_str)

    raw = await complete_chat(
        messages=[{"role": "user", "content": prompt}],
        cfg=cfg,
        max_tokens=8192,
    )

    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start == -1 or end == -1:
        # fallback：整段作为旁白
        return [{"role": "旁白", "text": text[:500]}]
    try:
        data = json.loads(cleaned[start:end + 1])
    except Exception:
        return [{"role": "旁白", "text": text[:500]}]
    if not isinstance(data, list):
        return [{"role": "旁白", "text": text[:500]}]
    # 过滤无效项
    return [d for d in data if isinstance(d, dict) and d.get("text")]


async def generate_audiobook(
    segments: list[dict[str, str]],
    voice_map: dict[str, str],
    narrator_voice: str,
    tts_cfg: TTSConfig,
    output_path: Path,
) -> Path:
    """逐段合成 TTS 并拼接为完整 mp3。

    Args:
        segments: [{role, text}] 段落列表
        voice_map: 角色名 → 音色 ID
        narrator_voice: 旁白音色 ID
        tts_cfg: TTS 引擎配置
        output_path: 输出 mp3 文件路径

    Returns:
        输出文件路径
    """
    try:
        from pydub import AudioSegment
    except ImportError:
        raise RuntimeError("pydub 未安装，请执行 pip install pydub")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    combined = AudioSegment.empty()
    silence = AudioSegment.silent(duration=400)  # 段间停顿

    for i, seg in enumerate(segments):
        role = seg.get("role", "旁白")
        text = seg.get("text", "").strip()
        if not text:
            continue

        voice = voice_map.get(role, narrator_voice)
        try:
            audio_bytes = await synthesize(text, voice, tts_cfg)
            if audio_bytes:
                import io
                segment_audio = AudioSegment.from_mp3(io.BytesIO(audio_bytes))
                combined += segment_audio + silence
        except Exception as exc:
            logger.warning("TTS 段落 %d 合成失败 (role=%s): %s", i, role, exc)
            continue

    if len(combined) == 0:
        raise RuntimeError("所有段落 TTS 合成均失败")

    combined.export(str(output_path), format="mp3")
    logger.info("有声书生成完成: %s (%.1f 秒)", output_path, len(combined) / 1000)
    return output_path
