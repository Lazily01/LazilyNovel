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
    - 其他（问答/讨论/改稿意见）→ 全部工具（保持原有能力）
    """
    msg = message or ""
    check_intent = any(w in msg for w in (
        "检查", "自检", "验收", "复核", "审稿", "看看有没有问题",
        "核查", "核对", "对照", "比对", "逐章", "只读",
    ))
    draft_intent = any(w in msg for w in (
        "写第", "写一", "写两", "写三", "下一章", "下一集",
        "再写", "接着写", "往下写", "写下去", "多写", "连写", "补写",
    ))
    edit_request = msg
    for phrase in ("修订建议", "修改建议", "改稿建议", "重写建议", "修正建议"):
        edit_request = edit_request.replace(phrase, "")
    edit_intent = any(w in edit_request for w in (
        "修订", "修改", "改稿", "改写", "重写", "修正", "补足",
    ))
    write_intent = draft_intent or edit_intent or ("继续" in msg and not check_intent)
    # 作者明确要求只读时，不把写入工具交给模型；提示词约束不能代替工具边界。
    if any(w in msg for w in (
        "只读", "不改", "不要修改", "无需修改", "不需要修改", "不必修改",
        "不要写入", "不写入", "不要落库", "不落库",
    )):
        write_intent = False
        edit_intent = False
        check_intent = True
    if edit_intent and not draft_intent:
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
    if write_intent and not check_intent and not edit_intent:
        return [
            get_story_outline,
            create_chapter,
            write_chapter,
        ]
    if check_intent and not write_intent:
        return [
            get_story_outline,
            search_chapter_content,
            search_character,
            search_world_state,
            check_chapter,
            check_appeal,
        ]
    return list(CONVERSATION_TOOLS)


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
