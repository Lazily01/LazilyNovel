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

__all__ = [
    "CONVERSATION_TOOLS",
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
