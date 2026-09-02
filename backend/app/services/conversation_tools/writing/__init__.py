"""写作工具包：公开 AI 工具 + stories.py 借用的锚点/文本工具名。

对外契约不变：
- conversation_tools/__init__.py 的 `from .writing import (...)` 路径
- routers/stories.py 的 `from app.services.conversation_tools.writing import
  _build_bible_anchor, _build_craft_anchor, _leaf_texts, _split_chapter_node`
"""
from __future__ import annotations

from ..anchors import _build_bible_anchor, _build_craft_anchor
from ..textutils import _leaf_texts, _split_chapter_node
from .tool_append import append_to_chapter
from .tool_check import check_chapter
from .tool_check_appeal import check_appeal
from .tool_create import create_chapter
from .tool_plan import plan_chapter
from .tool_progress import update_progress
from .tool_revise import revise_chapter
from .tool_rewrite import rewrite_chapter
from .tool_trait import update_character_trait
from .tool_write import write_chapter

__all__ = [
    "append_to_chapter",
    "check_appeal",
    "check_chapter",
    "create_chapter",
    "plan_chapter",
    "revise_chapter",
    "rewrite_chapter",
    "update_character_trait",
    "update_progress",
    "write_chapter",
    # stories.py 历史借用
    "_build_bible_anchor",
    "_build_craft_anchor",
    "_leaf_texts",
    "_split_chapter_node",
]
