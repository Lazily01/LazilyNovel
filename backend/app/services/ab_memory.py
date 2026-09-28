"""记忆链 A/B 实验观测件（临时实验设施，实验结束后移除）。

两个能力，都不改变正常路径的行为：

1. 观测：记录每次「事实层读取」——谁在什么上下文取了多少事实。
   落盘 JSONL：backend/var/ab_memory_events.jsonl
2. 切断（B 组）：旗标文件存在时，事实层返回空集，模拟「没有作品记忆」。
   旗标文件：backend/var/ab_memory_off.json（内容 = 被切断的 story_id）
   只对匹配的 story_id 生效，其他书完全不受影响。

切断边界（B 组 = 「运行时事实记忆」全部静默）：
  - get_story_world_state / _load_chapter_facts  → 空 world / 空列表
  - get_all_characters / get_foreshadowing / get_chapter_participants → 空
  - build_memory_injection（对话侧语义注入）→ None
  - 检索工具 search_character / search_world_state → 「没有记忆」文案
  保留：蓝图锚点、圣经锚点、上章结尾、大纲节点、对话历史——那是静态稿件，
  不是运行时记忆；A/B 要测的是「图谱事实记忆」对续写连贯性的贡献。

注意缓存：retrieval 工具有 _TOOL_CACHE（story 级），B 组开启前必须
_invalidate_story_cache，否则会漏出 A 组留下的记忆缓存。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger("services.ab_memory")

_VAR_DIR = Path(__file__).resolve().parents[1] / "var"
EVENTS_PATH = _VAR_DIR / "ab_memory_events.jsonl"
FLAG_PATH = _VAR_DIR / "ab_memory_off.json"


def _flag_story_id() -> int | None:
    """读切断旗标；文件不存在/损坏返回 None（= 正常 A 组行为）。"""
    try:
        raw = json.loads(FLAG_PATH.read_text("utf-8"))
        return int(raw.get("story_id"))
    except Exception:
        return None


def memory_cut_enabled(story_id: int) -> bool:
    """该作品是否处于「记忆切断」状态。"""
    return _flag_story_id() == int(story_id)


def log_event(story_id: int, source: str, **payload) -> None:
    """追加一条观测事件。失败静默——观测件绝不能弄坏写作。"""
    try:
        record = {"ts": round(time.time(), 3), "story_id": story_id, "source": source, **payload}
        with EVENTS_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        logger.debug("ab_memory log_event 失败", exc_info=True)


def empty_world_state() -> dict:
    """get_story_world_state 的 B 组返回值（与正常形状一致但全空）。"""
    return {
        "characters": [],
        "foreshadowing": [],
        "conflicts": [],
        "recent_events": [],
        "concepts": [],
        "locations": [],
    }


def set_memory_cut(story_id: int, enabled: bool) -> None:
    """实验控制：写/清切断旗标，并清掉两级缓存（工具层 + 事实聚合层）。

    不清缓存的话：B 组开启后，工具层 _TOOL_CACHE 里 A 组留下的记忆文案
    还会漏 15 分钟；关闭后同理漏「没有记忆」。所以每次切换都清。
    """
    _VAR_DIR.mkdir(parents=True, exist_ok=True)
    if enabled:
        FLAG_PATH.write_text(json.dumps({"story_id": int(story_id)}), "utf-8")
    else:
        FLAG_PATH.unlink(missing_ok=True)
    try:
        from app.services.conversation_tools.cache import _TOOL_CACHE
        from src.services.entity_aggregator import invalidate_cache as _agg_invalidate

        _TOOL_CACHE.clear()
        _agg_invalidate(str(story_id))
    except Exception:
        logger.warning("ab_memory 缓存清理失败", exc_info=True)
    log_event(
        story_id, "flag_toggled" if enabled else "flag_cleared",
        enabled=bool(enabled),
    )
