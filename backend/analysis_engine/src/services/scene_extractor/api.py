from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
from src.db import chapter_fact_store, chapter_store
from ._patterns import _scene_cache, _count_dialogue, _is_dialogue
from .segmentation import _split_into_scenes


def invalidate_scene_cache(novel_id: str) -> None:
    """Clear scene cache for a novel."""
    _scene_cache.pop(novel_id, None)


# ── Main entry points ────────────────────────────

async def extract_scenes(
    novel_id: str,
    chapter_num: int,
) -> list[dict]:
    """Extract scenes from a single chapter. Returns cached result if available."""
    if novel_id in _scene_cache and chapter_num in _scene_cache[novel_id]:
        return _scene_cache[novel_id][chapter_num]

    # Get chapter content
    chapter = await chapter_store.get_chapter_content(novel_id, chapter_num)
    if not chapter or not chapter.get("content"):
        return []

    content = chapter["content"]
    title = chapter.get("title", f"第{chapter_num}章")

    # Get chapter fact
    all_facts = await chapter_fact_store.get_all_chapter_facts(novel_id)
    fact_data = None
    for row in all_facts:
        if row.get("chapter_id") == chapter_num:
            try:
                fact_data = json.loads(row["fact_json"]) if isinstance(row["fact_json"], str) else row["fact_json"]
            except (json.JSONDecodeError, KeyError):
                pass
            break

    scenes = _split_into_scenes(content, title, chapter_num, fact_data)

    # Cache
    if novel_id not in _scene_cache:
        _scene_cache[novel_id] = {}
    _scene_cache[novel_id][chapter_num] = scenes

    return scenes


async def get_chapter_scenes(
    novel_id: str,
    chapter_start: int,
    chapter_end: int,
) -> dict:
    """Get scenes for a range of chapters."""
    result: dict[int, list[dict]] = {}
    for ch_num in range(chapter_start, chapter_end + 1):
        scenes = await extract_scenes(novel_id, ch_num)
        if scenes:
            result[ch_num] = scenes
    return result
