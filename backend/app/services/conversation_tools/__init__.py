"""AI 对话的工具集：检索（按需查作品记忆）+ 写作（把正文落库到作品）。

拆分为子模块（deps/cache/textutils/retrieval/anchors/writing），
公共导入路径不变：from app.services.conversation_tools import CONVERSATION_TOOLS, _ConvDeps
"""
from __future__ import annotations

from .anchors import (
    _bible_platform,
    _bible_word_count,
    _build_bible_anchor,
    _build_cold_start_seed,
    _build_craft_anchor,
    _build_writing_anchors,
    _load_bible,
)
from .cache import (
    _BEATS_CACHE,
    _BEATS_TTL,
    _CACHE_FAIL_MARKERS,
    _CACHE_MAX_ENTRIES,
    _CACHE_TTL_SECONDS,
    _TOOL_CACHE,
    _cache_get,
    _cache_set,
    _invalidate_story_cache,
)
from .deps import _ConvDeps
from .retrieval import (
    _render_outline_status,
    _render_outline_tree,
    get_story_outline,
    search_chapter_content,
    search_character,
    search_world_state,
)
from .textutils import _extract_volume_beats
from .writing import (
    append_to_chapter,
    check_appeal,
    check_chapter,
    create_chapter,
    plan_chapter,
    revise_chapter,
    rewrite_chapter,
    update_character_trait,
    update_progress,
    write_chapter,
)

CONVERSATION_TOOLS = [
    search_character,
    search_world_state,
    search_chapter_content,
    get_story_outline,
    plan_chapter,
    write_chapter,
    create_chapter,
    append_to_chapter,
    rewrite_chapter,
    revise_chapter,
    check_chapter,
    check_appeal,
    update_character_trait,
    update_progress,
]

def tools_for_message(message: str) -> list:
    """按作者本轮消息的意图装配工具集（2026-09-22 架构收口）。

    为什么不是「装全部工具 + 撞闸拒绝」：被拒的调用**照样消耗一个 agent 往返**
    （实测第 19 章 8 次工具里 3 次是撞闸，白等约 75 秒）。让 agent 根本看不到
    不该用的工具，才是真省。

    - 新写意图（写/继续/下一章/再写…）→ 只给「看大纲 / 建章 / 写章」
    - 改稿意图（修订/修改/重写…）→ 保留读正文和修订/重写工具
    - 检查意图（检查/自检/验收/复核…）→ 只给检查类 + 读正文
    - 其他（问答/讨论/改稿意见）→ 检索和检查，不授予正文写入
    """
    from .writing._guard import (
        _author_request_text,
        _author_write_intent,
        _is_append_paragraph_request,
    )

    msg = _author_request_text(message)
    check_intent = any(w in msg for w in (
        "检查", "自检", "验收", "复核", "审稿", "看看有没有问题",
        "核查", "核对", "对照", "比对", "逐章", "只读",
    ))
    draft_intent, edit_intent, targets = _author_write_intent(message)
    write_intent = draft_intent or edit_intent
    if targets == set():
        check_intent = True
    if edit_intent and not draft_intent:
        local_edit = any(word in msg for word in (
            "局部修订", "局部修改", "只改", "只修改", "仅修改", "仅改",
            "不要整章重写", "不要重写", "增量打磨", "保留原段",
        ))
        if local_edit:
            return [
                get_story_outline,
                search_chapter_content,
                search_character,
                search_world_state,
                revise_chapter,
                check_chapter,
                check_appeal,
            ]
        return [
            get_story_outline,
            search_chapter_content,
            search_character,
            search_world_state,
            revise_chapter,
            rewrite_chapter,
            check_chapter,
            check_appeal,
        ]
    if write_intent and not edit_intent:
        if _is_append_paragraph_request(message):
            tools = [
                get_story_outline,
                search_chapter_content,
                search_character,
                search_world_state,
                append_to_chapter,
            ]
            if check_intent:
                tools.extend([check_chapter, check_appeal])
            return tools
        tools = [
            get_story_outline,
            create_chapter,
            write_chapter,
        ]
        if check_intent:
            tools.extend([search_chapter_content, check_chapter, check_appeal])
        if any(word in msg for word in ("记忆", "查询", "查阅", "物品轨迹", "人物状态", "未解伏笔")):
            tools.extend([search_world_state, search_character])
            if search_chapter_content not in tools:
                tools.append(search_chapter_content)
        return tools
    if check_intent and not write_intent:
        return [
            get_story_outline,
            search_chapter_content,
            search_character,
            search_world_state,
            check_chapter,
            check_appeal,
        ]
    if write_intent:
        return list(CONVERSATION_TOOLS)
    body_writers = {create_chapter, write_chapter, append_to_chapter, revise_chapter, rewrite_chapter}
    return [tool for tool in CONVERSATION_TOOLS if tool not in body_writers]


__all__ = [
    "CONVERSATION_TOOLS",
    "tools_for_message",
    "_ConvDeps",
    # cache（测试通过 ct._cache_get / ct._invalidate_story_cache 访问）
    "_TOOL_CACHE",
    "_CACHE_TTL_SECONDS",
    "_CACHE_MAX_ENTRIES",
    "_CACHE_FAIL_MARKERS",
    "_cache_get",
    "_cache_set",
    "_invalidate_story_cache",
    "_BEATS_CACHE",
    "_BEATS_TTL",
    # anchors / textutils（测试与调试复用）
    "_bible_platform",
    "_bible_word_count",
    "_build_bible_anchor",
    "_build_cold_start_seed",
    "_build_craft_anchor",
    "_build_writing_anchors",
    "_load_bible",
    "_extract_volume_beats",
    # retrieval / writing 工具
    "_render_outline_status",
    "_render_outline_tree",
    "get_story_outline",
    "search_chapter_content",
    "search_character",
    "search_world_state",
    "append_to_chapter",
    "check_appeal",
    "check_chapter",
    "create_chapter",
    "plan_chapter",
    "rewrite_chapter",
    "revise_chapter",
    "update_character_trait",
    "update_progress",
    "write_chapter",
]
