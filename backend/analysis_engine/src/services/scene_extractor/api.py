from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
import json
from src.db import chapter_fact_store, chapter_store
from src.services.foreshadowing_service import source_digest, _load_source_texts
from src.services.entity_aggregator.chapter_facts import _load_chapter_facts
from ._patterns import _scene_cache, _count_dialogue, _is_dialogue
from .segmentation import _split_into_scenes

logger = logging.getLogger(__name__)
_scene_cache_versions: dict[tuple[str, int], str] = {}


def invalidate_scene_cache(novel_id: str) -> None:
    """Clear scene cache for a novel."""
    _scene_cache.pop(novel_id, None)
    for key in list(_scene_cache_versions):
        if key[0] == novel_id:
            _scene_cache_versions.pop(key, None)


# ── Main entry points ────────────────────────────

async def extract_scenes(
    novel_id: str,
    chapter_num: int,
) -> list[dict]:
    """Extract scenes from a single chapter. Returns cached result if available."""
    # Get chapter content
    chapter = await chapter_store.get_chapter_content(novel_id, chapter_num)
    if not chapter or not chapter.get("content") or chapter.get("is_excluded"):
        return []

    content = chapter["content"]
    title = chapter.get("title", f"第{chapter_num}章")
    digest = source_digest(content)
    key = (novel_id, chapter_num)

    # Get chapter fact
    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_num, last_n=1)
    fact_data = next((f.model_dump() for f in facts
                      if f.chapter_id == chapter_num and f.source_digest == digest), None)
    latest = await chapter_store.get_chapter_content(novel_id, chapter_num)
    if (not latest or latest.get("content") != content
            or latest.get("title", f"第{chapter_num}章") != title or latest.get("is_excluded")):
        from shared.exceptions import BadRequest
        raise BadRequest("场景读取期间章节已变化，请刷新后重试")
    cache_version = source_digest(json.dumps([content, title, fact_data], ensure_ascii=False, sort_keys=True))
    if _scene_cache_versions.get(key) == cache_version and chapter_num in _scene_cache.get(novel_id, {}):
        return _scene_cache[novel_id][chapter_num]

    scenes = _split_into_scenes(content, title, chapter_num, fact_data)

    # Cache
    if novel_id not in _scene_cache:
        _scene_cache[novel_id] = {}
    _scene_cache[novel_id][chapter_num] = scenes
    _scene_cache_versions[key] = cache_version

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

    精修失败或正文版本变化时显式报错；不把旧结果写成当前精修。
    这条按需展示增强不在主分析循环中。
    """
    from src.db import chapter_fact_store
    from src.extraction.scene_llm_extractor import SceneLLMExtractor
    from src.infra.llm_client import get_llm_client
    from shared.exceptions import BadRequest
    from src.infra.context_budget import get_budget

    limit = get_budget().scene_max_chapter_len
    if len(chapter_text) > limit:
        raise BadRequest(f"本章超过当前场景精修长度预算（{limit}字符）；请使用完整规则场景或切换更大上下文模型")

    expected_digest = source_digest(chapter_text)
    if not fact.source_digest or fact.source_digest != expected_digest:
        raise BadRequest("事实与当前正文版本不一致，请先同步记忆")
    verified_facts = await _load_chapter_facts(novel_id, chapter_end=chapter_num, last_n=1)
    verified = next((f for f in verified_facts if f.chapter_id == chapter_num), None)
    normalized_input = fact.model_copy(update={"novel_id": novel_id, "chapter_id": chapter_num})
    if verified is None or chapter_fact_store._scene_fact_signature(verified) != chapter_fact_store._scene_fact_signature(normalized_input):
        raise BadRequest("源事实已变化或尚未完整同步，请先同步记忆")
    raw = await chapter_fact_store.get_chapter_fact(novel_id, chapter_pk)
    expected_fact_json = (raw or {}).get("fact")
    if not isinstance(expected_fact_json, dict):
        raise BadRequest("源事实尚未完整同步，请先同步记忆")
    from src.models.chapter_fact import ChapterFact
    try:
        raw_normalized = ChapterFact.model_validate(dict(expected_fact_json,
            novel_id=novel_id, chapter_id=chapter_num))
    except ValueError as error:
        raise BadRequest("源事实格式不完整，请先同步记忆") from error
    if chapter_fact_store._scene_fact_signature(raw_normalized) != chapter_fact_store._scene_fact_signature(verified):
        raise BadRequest("源事实已变化，请重新打开后精修")
    texts = await _load_source_texts(novel_id, {chapter_num})
    if source_digest(texts.get(chapter_num, "")) != expected_digest:
        raise BadRequest("正文已变化，请先同步记忆")

    try:
        scenes = await SceneLLMExtractor(get_llm_client()).extract(
            chapter_text, chapter_num, verified.model_copy(deep=True),
        )
    except Exception as e:
        logger.warning("LLM 场景提取失败 chapter=%d error=%s", chapter_num, type(e).__name__)
        raise BadRequest("场景精修未完成，请重试或检查模型连接") from e

    texts = await _load_source_texts(novel_id, {chapter_num})
    if source_digest(texts.get(chapter_num, "")) != expected_digest:
        raise BadRequest("精修期间正文已变化，旧结果未写入，请重新精修")
    written = await chapter_fact_store.update_scenes(
        novel_id, chapter_pk, scenes, expected_source_digest=expected_digest,
        expected_fact_json=expected_fact_json, expected_content=chapter_text,
    )
    if not written:
        raise BadRequest("正文或事实版本已变化，旧精修结果未写入，请重试")
    # A verified empty array is a real result, not a parse/network failure.
    _scene_cache.get(novel_id, {}).pop(chapter_num, None)
    _scene_cache_versions.pop((novel_id, chapter_num), None)

    return scenes
