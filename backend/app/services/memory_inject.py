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
    settings = c.get("author_settings") or []
    if settings:
        parts.append("作者设定:" + "；".join(settings))
    return "，".join(parts)


def _format_semantic_results(result: dict, max_lines: int = 8) -> list[str]:
    """将 graph_search 返回的 nodes/edges 格式化为注入行。"""
    lines: list[str] = []

    for node in (result.get("nodes") or [])[:max_lines]:
        name = node.get("name", "")
        if not name:
            continue
        summary = node.get("summary", "")
        labels = node.get("labels") or []
        label = next((lbl for lbl in labels if lbl != "Entity"), "") if labels else ""
        if summary:
            lines.append(f"- {name}{'（'+label+'）' if label else ''}：{summary[:120]}")
        else:
            lines.append(f"- {name}{'（'+label+'）' if label else ''}")
        if len(lines) >= max_lines:
            return lines

    for edge in (result.get("edges") or []):
        fact = edge.get("fact", "")
        if fact and len(lines) < max_lines:
            lines.append(f"- 关系: {fact[:150]}")

    return lines


def _frame_disclaimer(lines: list[str]) -> str:
    """非当前时层的事件（梦境/回忆/转述/计划）随事实一起声明，防止对话把「梦见/听说」当「发生」。"""
    if any(marker in line for line in lines for marker in
           ("【梦境】", "【回忆】", "【转述】", "【计划】", "【时层待核】")):
        return "\n注意：带【】前缀的事件属于梦境/回忆/转述/计划等叙事层，不是当前已发生的现实，不要当作事实引用。"
    return ""


async def build_memory_injection(
    user_message: str,
    story_id: int,
    *,
    max_chars: int = 2000,
    timeout: float = 1.5,
    chapter_end: int | None = None,
) -> str:
    """从作品记忆中检索与当前消息相关的角色/伏笔/事件，返回注入文本（空串=无匹配）。

    检索策略（双层降级）：
    1. 优先语义检索：graph_search 做向量+BM25 混合检索，
       能理解"矛盾激化""关系变化"等语义（关键词匹配抓不到）。
    2. 降级关键词匹配：语义检索超时/失败或无结果时，回退到 world_state 关键词匹配。

    性能保障：两层都受 timeout 限制，超时直接降级为不注入。
    """
    if not user_message.strip():
        return ""

    # A/B 实验观测件：B 组旗标命中 → 不注入记忆
    from app.services import ab_memory

    if ab_memory.memory_cut_enabled(story_id):
        ab_memory.log_event(story_id, "inject_cut", message=user_message[:60])
        return ""

    import asyncio

    # 1) 语义检索优先：能抓住语义类问题（"主角和反派的矛盾怎么激化的"）
    try:
        from app.services import memory_facts

        sem_result = await asyncio.wait_for(
            memory_facts.search_graph(story_id, user_message, num_results=10, chapter_end=chapter_end),
            timeout=timeout,
        )
        sem_lines = _format_semantic_results(sem_result)
        if sem_lines:
            text = "\n".join(sem_lines)[:max_chars]
            return (
                f"\n\n## 作品记忆（基于作品事实检索）\n以下是与当前问题相关的作品设定，请基于这些事实回答，不要编造："
                f"{_frame_disclaimer(sem_lines)}\n{text}"
            )
    except Exception as exc:
        logger.debug("事实检索降级（超时/不可用）: %s", exc)

    # 2) 降级：关键词匹配（原逻辑）
    try:
        from app.services import memory_facts

        world = await asyncio.wait_for(
            memory_facts.get_story_world_state(
                story_id, chapter_end=chapter_end, include_planned_foreshadowing=False,
                verified_only=True,
            ),
            timeout=timeout,
        )
    except Exception as exc:
        logger.debug("作品记忆注入降级（超时/不可用）: %s", exc)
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
    return (
        f"\n\n## 作品记忆（基于当前对话匹配）\n以下是与当前问题相关的作品设定，请基于这些事实回答，不要编造："
        f"{_frame_disclaimer(lines)}\n{text}"
    )
