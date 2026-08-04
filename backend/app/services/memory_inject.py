"""作品记忆注入：从用户消息提取关键词，检索作品记忆（角色/伏笔/事件）注入 system prompt。

移植自 WxClaw buildMemoryPrompt 思路（关键词 → 记忆库检索 → 注入），
但数据源是小说作品记忆（world_state），而非通用用户记忆。
这是产品定位的核心：AI 对话必须感知作者的角色/伏笔/设定。
"""
from __future__ import annotations

import re

from app.core.logging import get_logger

logger = get_logger("services.memory_inject")

_STOP_WORDS = {
    "的", "了", "是", "在", "我", "你", "他", "她", "它", "们", "和", "与",
    "或", "吧", "呢", "啊", "吗", "请", "帮", "给", "个", "这", "那", "就",
    "都", "也", "要", "会", "能", "不", "没", "有", "一", "下", "上", "去",
    "来", "说", "看", "做", "写", "章", "节", "现在", "觉得", "感觉", "想问",
}

_RE_PUNCT = re.compile(r"[，。！？、；：\s\n,.!?;:'\"(){}\[\]【】《》“”‘’]")


def _extract_keywords(text: str, limit: int = 5) -> list[str]:
    """提取关键词：去标点 + 停用词，取有意义的词。"""
    parts = _RE_PUNCT.sub(" ", text or "")
    return [
        w for w in parts.split(" ")
        if len(w) >= 2 and w not in _STOP_WORDS
    ][:limit]


def _segments(text: str, min_len: int = 2, max_len: int = 4) -> list[str]:
    """中文滑窗片段：生成所有长度 2-4 的连续子串（无空格语言用片段匹配）。"""
    t = text or ""
    if len(t) < min_len:
        return []
    segs = []
    for size in range(min_len, min(max_len, len(t)) + 1):
        for i in range(len(t) - size + 1):
            segs.append(t[i:i + size])
    # 控制数量：最多取前 200 个
    return segs[:200]


def _char_summary(c: dict) -> str:
    """角色实体 → 一句话摘要。"""
    name = c.get("name", "")
    props = c.get("properties", {}) or {}
    personality = props.get("personality", "")
    motivation = props.get("motivation", "")
    current = props.get("current_state", "")
    parts = [name]
    if personality:
        parts.append(f"性格:{personality}")
    if motivation:
        parts.append(f"动机:{motivation}")
    if current:
        parts.append(f"现状:{current}")
    return "，".join(parts)


async def build_memory_injection(
    user_message: str,
    story_id: int,
    *,
    max_chars: int = 2000,
    timeout: float = 1.5,
) -> str:
    """从作品记忆中检索与当前消息相关的角色/伏笔/事件，返回注入文本（空串=无匹配）。

    匹配策略：
    1. 用户消息中出现的角色名 → 注入该角色档案
    2. 关键词命中伏笔/事件描述 → 注入相关内容

    性能保障：world_state 有 60s TTL 缓存（novel_graph_service）；
    timeout 超时直接降级为不注入——对话首包不能被图谱检索拖慢。
    """
    if not user_message.strip():
        return ""
    try:
        import asyncio
        from app.services import novel_graph_service

        world = await asyncio.wait_for(
            novel_graph_service.get_story_world_state(story_id),
            timeout=timeout,
        )
    except Exception as exc:
        logger.debug("作品记忆注入降级（图谱慢/不可用）: %s", exc)
        return ""

    keywords = _extract_keywords(user_message)
    # 中文无空格，滑窗片段用于匹配伏笔/事件描述
    segs = _segments(user_message)
    lines: list[str] = []

    # 1) 角色匹配：消息里出现角色名 → 注入该角色
    for c in world.get("characters") or []:
        name = c.get("name", "")
        if not name:
            continue
        if name in user_message or any(k and k in name for k in keywords):
            lines.append(f"- {_char_summary(c)}")
            if len(lines) >= 6:
                break

    # 2) 伏笔匹配：关键词或滑窗片段命中伏笔描述
    if len(lines) < 6:
        for f in world.get("foreshadowing") or []:
            name = f.get("name", "")
            summary = str(f.get("summary") or f.get("description") or "")[:100]
            if not name and not summary:
                continue
            haystack = f"{name} {summary}"
            if any(k and k in haystack for k in keywords) or any(s in haystack for s in segs):
                status = f.get("properties", {}).get("status", "") if isinstance(f.get("properties"), dict) else ""
                lines.append(f"- 伏笔「{name or summary[:40]}」{('（'+status+'）') if status else ''}")
                if len(lines) >= 8:
                    break

    # 3) 事件/冲突匹配
    if len(lines) < 6:
        for ev in (world.get("recent_events") or [])[:5] + (world.get("conflicts") or [])[:5]:
            fact = ev.get("fact", "")
            if not fact:
                continue
            if any(k and k in fact for k in keywords) or any(s in fact for s in segs):
                lines.append(f"- 事件: {fact[:120]}")
                if len(lines) >= 8:
                    break

    if not lines:
        return ""

    text = "\n".join(lines)[:max_chars]
    return f"\n\n## 作品记忆（基于当前对话匹配）\n以下是与当前问题相关的作品设定，请基于这些事实回答，不要编造：\n{text}"
