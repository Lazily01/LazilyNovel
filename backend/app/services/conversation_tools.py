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
        logger.debug("search_character 失败: %s", exc)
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
        logger.debug("search_foreshadowing 失败: %s", exc)
        return "（图谱检索失败）"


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
        return "\n".join(f"- {f[:150]}" for f in facts[:10])[:1500]
    except Exception as exc:
        logger.debug("search_events 失败: %s", exc)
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
        return "\n".join(f"- {f[:150]}" for f in facts[:10])[:1500]
    except Exception as exc:
        logger.debug("search_conflicts 失败: %s", exc)
        return "（图谱检索失败）"


CONVERSATION_TOOLS = [
    search_character,
    search_foreshadowing,
    search_events,
    search_conflicts,
]
