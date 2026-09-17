"""创作蓝图服务（包）：生成 / 持久化 / 滚动 / 回填 / 自检 / 形态互转。

对外契约保持 `from app.services.blueprint_service import X` 不变，
内部按域拆分子模块（见各 _*.py 文件头注释）。
"""
from __future__ import annotations

from ._absorb import _ABSORB_SYSTEM, absorb_volume_facts
from ._chapter_story import (
    _STORY_SYSTEM,
    _parse_story_block,
    backfill_chapter_stories,
    generate_chapter_story,
    save_chapter_story,
)
from ._consistency import check_chapter_consistency, check_chapter_story_adherence
from ._generate import (
    _BLUEPRINT_SYSTEM,
    _collect_chapter_facts,
    _collect_outline_text,
    blueprint_from_materials,
    generate_blueprint,
)
from ._materials import _BLUEPRINT_PARSE_SYSTEM, _alias_match_keys, parse_blueprint_materials
from ._roll import roll_blueprint
from ._schema import (
    _contract_chapters,
    _merge_blueprint,
    empty_blueprint,
    normalize_blueprint,
)
from ._shape import downgrade_blueprint_to_short, upgrade_blueprint_to_long
from ._store import (
    BLUEPRINT_TYPE,
    get_story_blueprint,
    save_story_blueprint,
    update_story_blueprint_inplace,
)
from ._sync import (
    outline_nodes_from_acts,
    sync_acts_from_outline,
    sync_blueprint_with_outline,
    sync_outline_from_blueprint,
)

__all__ = [
    # 持久化
    "BLUEPRINT_TYPE",
    "get_story_blueprint",
    "save_story_blueprint",
    "update_story_blueprint_inplace",
    "empty_blueprint",
    # 生成 / 归一
    "normalize_blueprint",
    "_contract_chapters",
    "_merge_blueprint",
    "blueprint_from_materials",
    "generate_blueprint",
    # 章故事
    "backfill_chapter_stories",
    "generate_chapter_story",
    "save_chapter_story",
    # 自检 / 形态 / 材料 / 滚动 / 回填
    "check_chapter_consistency",
    "check_chapter_story_adherence",
    "upgrade_blueprint_to_long",
    "downgrade_blueprint_to_short",
    "parse_blueprint_materials",
    "roll_blueprint",
    "absorb_volume_facts",
    # 大纲树 ↔ 蓝图同步
    "sync_acts_from_outline",
    "sync_blueprint_with_outline",
    "outline_nodes_from_acts",
    "sync_outline_from_blueprint",
    # 内部复用（addon / 测试 / 跨模块）
    "_collect_chapter_facts",
    "_collect_outline_text",
    "_BLUEPRINT_SYSTEM",
    "_BLUEPRINT_PARSE_SYSTEM",
    "_ABSORB_SYSTEM",
    "_STORY_SYSTEM",
    "_parse_story_block",
    "_alias_match_keys",
]
