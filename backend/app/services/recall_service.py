"""写作时上下文召回：从作品记忆检索与当前写作内容相关的角色/伏笔/事实。

与 memory_inject 的分工：
- memory_inject：AI 对话时注入 system prompt（给 LLM 看）
- recall：写作编辑器光标上下文召回（给人看，侧边栏呈现）

复用 memory_facts.search_graph（关键词打分检索 + world_state 缓存），
超时降级返回空结果，绝不阻塞写作。
"""
from __future__ import annotations

import asyncio

from app.core.logging import get_logger

logger = get_logger("services.recall")

MIN_CONTEXT_CHARS = 8
TIMEOUT_S = 2.0


def _empty(degraded: bool = False) -> dict:
    return {
        "characters": [],
        "foreshadowing": [],
        "related_facts": [],
        "degraded": degraded,
    }


async def recall_for_context(story_id: int, context: str, *, chapter_end: int | None = None) -> dict:
    """召回与 context 相关的角色/伏笔/事实。"""
    if len((context or "").strip()) < MIN_CONTEXT_CHARS:
        return _empty()

    try:
        from app.services import memory_facts

        result = await asyncio.wait_for(
            memory_facts.search_graph(story_id, context, num_results=12, **({"chapter_end": chapter_end} if chapter_end is not None else {})),
            timeout=TIMEOUT_S,
        )
    except Exception:
        # 图谱慢/不可用：静默降级，不打扰写作
        logger.warning("recall degraded story=%s", story_id)
        return _empty(degraded=True)

    characters: list[dict] = []
    foreshadowing: list[dict] = []
    for node in result.get("nodes") or []:
        name = node.get("name", "")
        if not name:
            continue
        item = {"name": name, "summary": (node.get("summary") or "")[:200]}
        labels = node.get("labels") or []
        if "Foreshadowing" in labels:
            foreshadowing.append(item)
        else:
            # Character / Location 等实体统一按"相关实体"呈现
            characters.append(item)

    facts = [
        {"fact": (edge.get("fact") or "")[:200]}
        for edge in (result.get("edges") or [])
        if edge.get("fact")
    ]

    return {
        "characters": characters[:3],
        "foreshadowing": foreshadowing[:2],
        "related_facts": facts[:3],
        "degraded": False,
    }
