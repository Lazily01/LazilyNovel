from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
from src.db import chapter_fact_store, chapter_store
from ._patterns import _scene_cache, _count_dialogue, _is_dialogue
from .segmentation import _split_into_scenes

logger = logging.getLogger(__name__)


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


async def extract_all_scenes(novel_id: str) -> list[dict]:
    """全书场景（规则版，跨章拍平）—— 供「按实体过滤」的消费方使用。

    与 ``chapter_fact_store.get_all_scenes`` 的区别：后者读 LLM 抽取结果
    （``scenes_json`` 列），本函数用规则版现算。消费方应按「LLM 优先 → 规则回退」
    的组合使用，与 ``/scenes/{n}`` 端点的策略保持一致。

    输出形状与 ``get_all_scenes`` 对齐：每项补 ``chapter`` 章号与 ``index``。
    """
    chapters = await chapter_store.list_chapters(novel_id)
    out: list[dict] = []
    for c in chapters:
        ch_num = c.get("chapter_num")
        if not ch_num:
            continue
        scenes = await extract_scenes(novel_id, ch_num)
        for idx, scene in enumerate(scenes):
            item = dict(scene)
            item["chapter"] = ch_num
            item.setdefault("index", idx)
            out.append(item)
    return out


async def extract_scenes_llm(
    novel_id: str,
    chapter_pk: int,
    chapter_num: int,
    chapter_text: str,
    fact,
) -> list[dict]:
    """用 LLM 抽取单章场景并写入 ``chapter_facts.scenes_json`` —— **按需调用**。

    2026-09-15 前这段逻辑跑在分析主循环里（每章一次 LLM 调用），现改为按需：
    只有用户在场景库页点「用 AI 精修本章」时才会执行。

    它不是「世界观抽取」：ChapterFact 的十类字段由**一次**调用全部产出、服务六个
    工作台 tab；而场景是**另一次**独立调用，只服务场景库页与「编辑世界」的地点
    详情两个展示型消费者 —— 主链路不该为「可能永远不点开的页面」每章付费。

    失败返回 ``[]`` 且只记 warning（调用方据此提示用户），与旧的自动路径行为一致：
    场景是展示增强，不该让调用方整体失败。
    """
    from src.db import chapter_fact_store
    from src.extraction.scene_llm_extractor import SceneLLMExtractor
    from src.infra.llm_client import get_llm_client

    try:
        scenes = await SceneLLMExtractor(get_llm_client()).extract(
            chapter_text, chapter_num, fact,
        )
    except Exception as e:
        logger.warning("LLM 场景提取失败 (chapter %d): %s", chapter_num, e)
        return []

    if scenes:
        await chapter_fact_store.update_scenes(novel_id, chapter_pk, scenes)
        # 该章的规则版缓存必须失效：否则前端仍可能拿到旧的规则结果，
        # 表现为「点了精修但页面没变」。
        _scene_cache.get(novel_id, {}).pop(chapter_num, None)

    return scenes
