"""AI 对话的检索工具：LLM 按需调用（而非每条消息强制注入记忆）。

用户问角色/伏笔/事件/设定时，LLM 自主决定调用对应工具获取作品记忆；
闲聊/写作类问题不触发图谱检索——零开销。
"""
from __future__ import annotations

from dataclasses import dataclass

from pydantic_ai import RunContext

from app.core.logging import get_logger

logger = get_logger("services.conversation_tools")


@dataclass
class _ConvDeps:
    """对话工具依赖：故事 ID。"""

    story_id: int


async def search_character(ctx: RunContext[_ConvDeps], name: str) -> str:
    """查询角色的性格、动机、当前状态和关系。参数 name 为角色名。

    使用场景：用户问某个角色的设定、动机、处境，或角色间的关系时。
    """
    if not name.strip():
        return "请提供角色名"
    try:
        from app.services.novel_graph_service import get_all_characters, get_character_relationships

        characters = await get_all_characters(ctx.deps.story_id)
        match = None
        for c in characters:
            cname = c.get("name", "")
            if cname and (cname == name or name in cname or cname in name):
                match = c
                break
        if not match:
            return f"作品记忆中未找到角色「{name}」。"
        props = match.get("properties", {}) or {}
        lines = [
            f"角色：{match.get('name', name)}",
            f"性格：{props.get('personality', '未知')}",
            f"动机：{props.get('motivation', '未知')}",
            f"当前状态：{props.get('current_state', '未知')}",
        ]
        try:
            rels = await get_character_relationships(ctx.deps.story_id, match.get("name", name))
            if rels:
                lines.append("关系：")
                for r in rels[:8]:
                    lines.append(f"- {r.get('fact', '')[:150]}")
        except Exception:
            pass
        return "\n".join(lines)[:1500]
    except Exception as exc:
        logger.warning("search_character 失败: %s", exc)
        return "（图谱检索失败）"


async def search_foreshadowing(ctx: RunContext[_ConvDeps]) -> str:
    """查询作品中未收束的伏笔和悬念。

    使用场景：用户问伏笔、悬念、埋下的线什么时候收。
    """
    try:
        from app.services.novel_graph_service import get_foreshadowing

        items = await get_foreshadowing(ctx.deps.story_id)
        if not items:
            return "作品记忆中暂无伏笔记录。"
        lines = []
        for f in items[:10]:
            name = f.get("name", "")
            props = f.get("properties", {}) or {}
            status = props.get("status", "")
            desc = str(f.get("summary") or f.get("description") or "")[:80]
            lines.append(f"- 「{name}」{('（'+status+'）') if status else ''} {desc}".rstrip())
        return "\n".join(lines)[:1500]
    except Exception as exc:
        logger.warning("search_foreshadowing 失败: %s", exc)
        return "（图谱检索失败）"


def _source_episodes(result: dict) -> list[str]:
    """从检索结果提取来源章节（Episodic 节点名，如「第3章 <标题>」）。"""
    sources: list[str] = []
    for ep in result.get("episodes", []) or []:
        name = str(ep.get("name", "") or "").strip()
        if name and name not in sources:
            sources.append(name)
    return sources[:3]


def _append_sources(text: str, result: dict, *, max_chars: int = 1500) -> str:
    """在结果末尾附上来源章节（引用溯源：AI 回答可标注出处）。"""
    sources = _source_episodes(result)
    if not sources:
        return text[:max_chars]
    return f"{text[:max_chars]}\n\n（以上信息出自：{'、'.join(sources)}）"


async def search_events(ctx: RunContext[_ConvDeps]) -> str:
    """查询作品中最近发生的关键事件。

    使用场景：用户问最近剧情、刚发生了什么、情节进展。
    """
    try:
        from app.services.novel_graph_service import search_graph

        result = await search_graph(ctx.deps.story_id, "关键事件 转折点 高潮", num_results=10)
        facts = [e.get("fact", "") for e in result.get("edges", []) if e.get("fact")]
        if not facts:
            return "作品记忆中暂无近期事件记录。"
        text = "\n".join(f"- {f[:150]}" for f in facts[:10])
        return _append_sources(text, result)
    except Exception as exc:
        logger.warning("search_events 失败: %s", exc)
        return "（图谱检索失败）"


async def search_conflicts(ctx: RunContext[_ConvDeps]) -> str:
    """查询作品中当前活跃的冲突和对立。

    使用场景：用户问现在的矛盾、对立、谁和谁在对抗。
    """
    try:
        from app.services.novel_graph_service import search_graph

        result = await search_graph(ctx.deps.story_id, "冲突 对抗 矛盾 危机", num_results=10)
        facts = [e.get("fact", "") for e in result.get("edges", []) if e.get("fact")]
        if not facts:
            return "作品记忆中暂无冲突记录。"
        text = "\n".join(f"- {f[:150]}" for f in facts[:10])
        return _append_sources(text, result)
    except Exception as exc:
        logger.warning("search_conflicts 失败: %s", exc)
        return "（图谱检索失败）"


# 章节正文检索单次返回的最大字符数（防止超出上下文窗口）
_CHAPTER_TEXT_MAX = 6000


async def search_chapter_content(
    ctx: RunContext[_ConvDeps],
    chapter_number: int | None = None,
    keyword: str = "",
) -> str:
    """获取章节正文（纯文本）。可指定章节号，或用关键词定位包含该词的一章。

    使用场景：用户问某章写了什么、某个情节/场景在哪一章、想回忆剧情细节时。
    chapter_number：章节号（第N章），不填则用 keyword 搜索。
    keyword：正文关键词，命中章节后返回该章开头部分。
    """
    try:
        from app.core.database import SessionLocal
        from app.models.chapter import Chapter

        with SessionLocal() as db:
            query = db.query(Chapter).filter(Chapter.story_id == ctx.deps.story_id)
            if chapter_number is not None:
                chapter = query.filter(Chapter.chapter_number == chapter_number).first()
                if not chapter:
                    return f"作品中没有第 {chapter_number} 章。"
                matches = [chapter]
            elif keyword.strip():
                kw = keyword.strip()
                chapters = query.order_by(Chapter.chapter_number).all()
                matches = [
                    c for c in chapters
                    if c.novel_content and kw in _html_to_text(c.novel_content)
                ]
                if not matches:
                    return f"正文中没有找到包含「{kw}」的章节。"
            else:
                return "请提供章节号或关键词。"

            lines = []
            for ch in matches[:3]:
                text = _html_to_text(ch.novel_content or "")
                title = ch.title or f"第{ch.chapter_number}章"
                if keyword.strip() and kw in text:
                    # 关键词命中：返回命中处前后文（而非章节开头），
                    # AI 能直接看到具体情节原文（如「彼得伪装」「情书」）
                    head = _snippet_around(text, kw, _CHAPTER_TEXT_MAX)
                else:
                    head = text[: _CHAPTER_TEXT_MAX]
                lines.append(f"## 第{ch.chapter_number}章 {title}")
                lines.append(head)
                if len(text) > len(head):
                    lines.append("…（章节较长，以上为相关片段）")
            return "\n\n".join(lines)[: _CHAPTER_TEXT_MAX * 3]
    except Exception as exc:
        logger.warning("search_chapter_content 失败: %s", exc)
        return "（章节正文检索失败）"


def _snippet_around(text: str, keyword: str, max_chars: int) -> str:
    """返回关键词命中处前后文（关键词居中，前后各取一半）。"""
    pos = text.find(keyword)
    if pos < 0:
        return text[:max_chars]
    half = max_chars // 2
    start = max(0, pos - half)
    end = min(len(text), pos + len(keyword) + half)
    snippet = text[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{snippet}{suffix}"


def _html_to_text(html: str) -> str:
    """去掉 HTML 标签，转成纯文本。"""
    import re

    text = re.sub(r"<[^>]+>", "\n", html)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


CONVERSATION_TOOLS = [
    search_character,
    search_foreshadowing,
    search_events,
    search_conflicts,
    search_chapter_content,
]
