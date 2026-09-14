"""短剧剧本转换服务 — 将小说章节改编为标准短剧剧本格式。"""
from __future__ import annotations

import re
from collections.abc import AsyncGenerator

from app.core.logging import get_logger
from app.services.text_model import LONG_FORM_MAX_TOKENS, TextModelConfig, stream_with_system

logger = get_logger("services.script")

_SCRIPT_SYSTEM_PROMPT = """你是一位专业的短剧编剧，擅长将小说改编为{style}剧本。

【剧本格式要求】
严格使用以下标准短剧剧本格式输出：

---
第 X 集

场景 1：INT/EXT. 地点 - 时间（日/夜/黄昏/清晨）

【镜头】（镜头指示：景别 + 运动方式）
（角色动作/神态描写，简洁有力）

角色名：对白内容
角色名：（情绪/动作提示）对白内容

【转场】切到 / 淡入 / 闪回 / 慢镜头

---

【改编原则】
1. 每集时长控制在 1-3 分钟（竖屏短剧）或 3-5 分钟（横屏）
2. 对白精炼有力，删除一切书面化描述，改为口语
3. 每集结尾必须有钩子（悬念/反转/情绪高潮），让观众想划到下一集
4. 镜头指示要具体可执行（景别 + 运动 + 角度）
5. 动作描写用现在时，简短有力
6. 保留原著核心冲突和情感张力
7. 角色首次出场时括号注明外貌特征关键词

{extra_context}

直接输出剧本正文，不要任何解释或前言。"""

_SCRIPT_USER_TEMPLATE = """请将以下小说内容改编为{style}剧本，共 {max_episodes} 集。

【小说原文】
{text}

请开始改编："""


async def convert_to_script_stream(
    text: str,
    cfg: TextModelConfig,
    *,
    style: str = "竖屏短剧",
    max_episodes: int = 1,
    character_profiles: str = "",
    style_constraint: str = "",
) -> AsyncGenerator[str, None]:
    """将小说文本流式改编为短剧剧本。"""
    # 截断保护
    if len(text) > 30000:
        text = text[:30000]

    extra_parts: list[str] = []
    if character_profiles:
        extra_parts.append(f"【角色设定（必须严格匹配外貌/性格）】\n{character_profiles}")
    if style_constraint:
        extra_parts.append(f"【文风约束】\n{style_constraint}")

    extra_context = "\n\n".join(extra_parts)
    system_prompt = _SCRIPT_SYSTEM_PROMPT.format(style=style, extra_context=extra_context)
    user_content = _SCRIPT_USER_TEMPLATE.format(
        style=style, max_episodes=max_episodes, text=text
    )

    async for delta in stream_with_system(
        [{"role": "user", "content": user_content}],
        cfg,
        system_prompt=system_prompt,
        max_tokens=LONG_FORM_MAX_TOKENS,
        # 剧本改编含情节取舍判断(质量优先)：保留思考，默认低强度预算。
    ):
        yield delta


def html_to_plain(html: str) -> str:
    """去除 HTML 标签，返回纯文本。"""
    text = re.sub(r"<[^>]+>", "\n", html)
    text = re.sub(r"&[a-z]+;", lambda m: {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"'}.get(m.group(0), ""), text)
    # 合并多余空行
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
