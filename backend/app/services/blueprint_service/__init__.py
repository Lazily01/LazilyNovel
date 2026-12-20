"""创作蓝图服务（包）：生成 / 持久化 / 滚动 / 回填 / 自检 / 形态互转 / 与大纲同步。

对外契约保持 `from app.services.blueprint_service import X` 不变，
内部按域拆分子模块（见各 _*.py 文件头注释）。

## 定位：**章节级规划的唯一事实源**（2026-09-17 明确）

蓝图存在 `analysis_results(analysis_type="story_blueprint")`，是「篇/卷/章 + 每章要讲
什么 + 伏笔埋设回收章 + 人物状态 + 禁止提前 + 创作纪律 + 进度」的唯一权威。

其余都是它的**视图或投影**：

- `Story.plots`（大纲树，作者在大纲编辑器里看/改的那份）：改动经
  `_sync.sync_acts_from_outline` 同步进蓝图的 acts；plots 为空时用蓝图反向补齐
  （`_sync.sync_outline_from_blueprint`）。写作时的大纲工具也读它。
- 写作注入 `anchors._build_blueprint_anchor`：读蓝图（「本章要讲的故事 / 本章要埋收的伏笔」）。
- 蓝图契约里的 `beats` 字段：历史空置，读取时由 `_sync.beats_from_markdown` 从
  `craft_docs(kind="beats")` 投影（源在 craft_docs，不反向写）。
- `craft_docs`（另一张表）：只装**创作方法论材料**（DNA/节拍表/确认表/连续性账本），
  不参与章节级规划 —— 边界见 `app/models/craft_doc.py` 的 docstring。

**改动蓝图字段前先想清楚它有没有第二个写入者**：这个项目的历史事故（伏笔被整体覆盖、
acts 与 plots 互相漂移）都出自"同一个概念有两个写入者、没有同步"。
"""
from __future__ import annotations

from ._absorb import _ABSORB_SYSTEM, absorb_volume_facts
from ._chapter_card import (
    format_chapter_card_for_prompt,
    generate_chapter_card,
    has_chapter_card,
    save_chapter_card,
)
from ._chapter_story import (
    _STORY_SYSTEM,
    _parse_story_block,
    backfill_chapter_stories,
    generate_chapter_story,
    save_chapter_story,
)
from ._consistency import check_chapter_consistency, check_chapter_names, check_chapter_story_adherence
from ._generate import (
    _BLUEPRINT_SYSTEM,
    _collect_chapter_facts,
    _collect_outline_text,
    blueprint_from_materials,
    generate_blueprint,
)
from ._materials import _BLUEPRINT_PARSE_SYSTEM, _alias_match_keys, parse_blueprint_materials
from ._roll import roll_blueprint, sync_blueprint_progress, sync_blueprint_progress_after_commit
from ._schema import (
    CHAPTER_CARD_FIELDS,
    _contract_chapters,
    _merge_blueprint,
    empty_blueprint,
    extract_chapter_card,
    normalize_blueprint,
    normalize_chapter_card_input,
)
from ._shape import downgrade_blueprint_to_short, upgrade_blueprint_to_long
from ._store import (
    BLUEPRINT_TYPE,
    get_story_blueprint,
    save_story_blueprint,
    update_story_blueprint_inplace,
)
from ._sync import (
    beats_from_craft_doc,
    beats_from_markdown,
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
    # 章故事 & 结构化章设计卡
    "CHAPTER_CARD_FIELDS",
    "extract_chapter_card",
    "normalize_chapter_card_input",
    "has_chapter_card",
    "format_chapter_card_for_prompt",
    "generate_chapter_card",
    "save_chapter_card",
    "backfill_chapter_stories",
    "generate_chapter_story",
    "save_chapter_story",
    # 自检 / 形态 / 材料 / 滚动 / 回填
    "check_chapter_consistency",
    "check_chapter_names",
    "check_chapter_story_adherence",
    "upgrade_blueprint_to_long",
    "downgrade_blueprint_to_short",
    "parse_blueprint_materials",
    "roll_blueprint",
    "sync_blueprint_progress",
    "sync_blueprint_progress_after_commit",
    "absorb_volume_facts",
    # 大纲树 ↔ 蓝图同步
    "sync_acts_from_outline",
    "sync_blueprint_with_outline",
    "outline_nodes_from_acts",
    "sync_outline_from_blueprint",
    # 节拍：craft_docs(beats) Markdown → 蓝图 beats 契约
    "beats_from_markdown",
    "beats_from_craft_doc",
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
