"""分镜脚本生成服务 — 从章节正文生成结构化分镜脚本。"""
from __future__ import annotations

import json
import re
from typing import Any

from app.core.logging import get_logger
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.storyboard")

_STORYBOARD_PROMPT = """你是一位专业的影视分镜师，请将以下小说内容拆解为结构化的分镜脚本。

【风格】{style}
【每场景镜头数】约 {shots_per_scene} 个

【小说内容】
{text}

{character_context}

【输出要求】
严格按 JSON 数组格式输出（不要 markdown 代码块、不要额外说明），每个元素代表一个镜头：
[
  {{
    "scene": 1,
    "shot": 1,
    "scene_description": "INT/EXT. 地点 - 时间",
    "camera": "景别 + 运动方式（如：中景，缓慢推进）",
    "action": "画面中的动作/事件描述",
    "dialogue": "对白内容（无对白则空字符串）",
    "speaker": "说话角色名（无对白则空字符串）",
    "emotion": "情绪基调",
    "duration_sec": 3,
    "image_prompt": "English prompt for AI image generation, describing the visual frame in detail",
    "video_prompt": "English prompt for AI video generation, describing camera movement and action",
    "sfx": "音效/背景音乐提示（如：门铃声 / 紧张弦乐）"
  }}
]

注意：
1. image_prompt 和 video_prompt 必须用英文（给 AI 图片/视频生成模型用）
2. 其他字段用中文
3. duration_sec 根据内容复杂度给 2-6 秒
4. 场景切换时 scene 编号递增，同一场景内 shot 递增
5. 保持角色外貌描述一致性"""


async def generate_storyboard_script(
    chapter_content: str,
    character_profiles: str,
    cfg: TextModelConfig,
    *,
    style: str = "竖屏短剧",
    shots_per_scene: int = 6,
) -> list[dict[str, Any]]:
    """从章节正文生成结构化分镜脚本。"""
    # 截断保护
    if len(chapter_content) > 15000:
        chapter_content = chapter_content[:15000]

    character_context = ""
    if character_profiles:
        character_context = f"【角色设定（外貌描述必须严格匹配）】\n{character_profiles}"

    prompt = _STORYBOARD_PROMPT.format(
        style=style,
        shots_per_scene=shots_per_scene,
        text=chapter_content,
        character_context=character_context,
    )

    raw = await complete_chat(
        messages=[{"role": "user", "content": prompt}],
        cfg=cfg,
        max_tokens=8192,
    )

    # 解析 JSON
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start == -1 or end == -1:
        logger.warning("分镜脚本 JSON 解析失败：未找到数组")
        return []
    try:
        data = json.loads(cleaned[start:end + 1])
    except Exception as exc:
        logger.warning("分镜脚本 JSON 解析失败: %s", exc)
        return []
    if not isinstance(data, list):
        return []
    return data


def format_storyboard_markdown(shots: list[dict[str, Any]]) -> str:
    """将分镜脚本转为可读 Markdown 表格。"""
    if not shots:
        return "（无分镜数据）"

    lines = ["# 分镜脚本\n"]
    current_scene = -1
    for s in shots:
        scene_num = s.get("scene", 1)
        if scene_num != current_scene:
            current_scene = scene_num
            lines.append(f"\n## 场景 {scene_num}：{s.get('scene_description', '')}\n")
            lines.append("| 镜头 | 画面 | 镜头运动 | 对白 | 情绪 | 时长 | 音效 |")  # L3：第5列数据是 emotion，原表头误写「角色」
            lines.append("|------|------|----------|------|------|------|------|")

        dialogue = s.get("dialogue", "")
        speaker = s.get("speaker", "")
        dialogue_cell = f"{speaker}：{dialogue}" if dialogue else "—"
        lines.append(
            f"| {s.get('shot', '')} "
            f"| {s.get('action', '')} "
            f"| {s.get('camera', '')} "
            f"| {dialogue_cell} "
            f"| {s.get('emotion', '')} "
            f"| {s.get('duration_sec', 3)}s "
            f"| {s.get('sfx', '')} |"
        )

    # 附加 image/video prompt 部分
    lines.append("\n---\n## AI 生成 Prompt\n")
    for s in shots:
        lines.append(f"### 场景{s.get('scene', '')} 镜头{s.get('shot', '')}")
        if s.get("image_prompt"):
            lines.append(f"- **Image**: {s['image_prompt']}")
        if s.get("video_prompt"):
            lines.append(f"- **Video**: {s['video_prompt']}")
        lines.append("")

    return "\n".join(lines)
