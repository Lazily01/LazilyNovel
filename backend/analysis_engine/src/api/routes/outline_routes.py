"""四层大纲体系（L1总纲 / L2分卷 / L3单章节拍 / L4正文）。

- L1 全书总纲：主题/终极目标/结局方向/世界观红线/核心冲突（固定不动）
- L2 分卷大纲：卷级事件清单（事件名称+一句话说明），不拆单章
- L3 单章节拍大纲：由 L2 拆解生成，一章一条，6项：
  标题/叙事目标/出场角色/主要事件/情绪曲线/钩子+伏笔
- L4 正文：作者写的文字；写完用 ChapterFact 与 L3 节拍做漂移校验

四层独立存储；正文修改绝不自动改写大纲。
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging
import re
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.db import novel_store
from src.infra.llm_client import get_llm_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/novels/{novel_id}/outline", tags=["outline"])

# KV keys in analyzer_app_settings
_L1_KEY = "outline_l1_{id}"
_L2_KEY = "outline_l2_{id}"
_L3_KEY = "outline_l3_{id}"


async def _kv_get(key: str) -> Any | None:
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerAppSetting
    from src.db.database import async_session

    async with async_session() as session:
        result = await session.scalar(
            select(AnalyzerAppSetting.value).where(AnalyzerAppSetting.key == key)
        )
    if not result:
        return None
    try:
        return json.loads(result)
    except Exception:
        return None


async def _kv_put(key: str, value: Any) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from shared.models.analyzer import AnalyzerAppSetting
    from src.db.database import async_session

    raw = json.dumps(value, ensure_ascii=False)
    async with async_session() as session:
        await session.execute(
            pg_insert(AnalyzerAppSetting)
            .values(key=key, value=raw)
            .on_conflict_do_update(
                index_elements=[AnalyzerAppSetting.key],
                set_={"value": raw},
            )
        )
        await session.commit()


async def _novel_or_404(novel_id: str) -> dict:
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")
    return novel


# ── L1 总纲 ────────────────────────────────────────────────────────────────
class L1Outline(BaseModel):
    theme: str = ""            # 核心主题
    goal: str = ""             # 主角终极目标
    fear: str = ""             # 最深恐惧
    ending: str = ""           # 结局方向（开放式/复仇/登顶）
    redlines: list[str] = []   # 硬性世界观红线
    conflict: str = ""         # 核心冲突（对抗的势力/宿命）


@router.get("/l1")
async def get_l1(novel_id: str):
    await _novel_or_404(novel_id)
    return {"outline": await _kv_get(_L1_KEY.format(id=novel_id)) or {}}


@router.put("/l1")
async def put_l1(novel_id: str, body: L1Outline):
    await _novel_or_404(novel_id)
    await _kv_put(_L1_KEY.format(id=novel_id), body.model_dump())
    return {"ok": True}


# ── L2 分卷大纲 ─────────────────────────────────────────────────────────────
class L2Item(BaseModel):
    text: str
    description: str = ""  # 一句话说明
    children: list["L2Item"] = []


@router.get("/l2")
async def get_l2(novel_id: str):
    """返回分卷大纲（事件名称+描述）。兼容旧数据（无 description）。"""
    await _novel_or_404(novel_id)
    outline = await _kv_get(_L2_KEY.format(id=novel_id))
    if outline is None:
        # 兼容旧 key（outline_{id}）
        outline = await _kv_get(f"outline_{novel_id}")
    return {"outline": outline or [], "generated": bool(outline)}


@router.put("/l2")
async def put_l2(novel_id: str, body: list[L2Item]):
    """保存编辑后的分卷大纲（L2 可编辑，四层独立存储）。"""
    await _novel_or_404(novel_id)
    await _kv_put(_L2_KEY.format(id=novel_id), [i.model_dump() for i in body])
    return {"ok": True}


# ── L3 单章节拍大纲 ────────────────────────────────────────────────────────
class Beat(BaseModel):
    chapter: int
    title: str = ""          # 本章标题
    goal: str = ""           # 叙事目标（这章必须完成什么）
    characters: list[str] = []  # 核心出场角色
    events: str = ""         # 主要事件
    emotion: str = ""        # 情绪曲线（压抑→爆发）
    hook: str = ""           # 钩子/结尾悬念
    foreshadow: str = ""     # 需要埋的伏笔


@router.get("/l3")
async def get_l3(novel_id: str):
    await _novel_or_404(novel_id)
    return {"beats": await _kv_get(_L3_KEY.format(id=novel_id)) or []}


@router.put("/l3")
async def put_l3(novel_id: str, body: list[Beat]):
    await _novel_or_404(novel_id)
    await _kv_put(_L3_KEY.format(id=novel_id), [b.model_dump() for b in body])
    return {"ok": True}


_L3_GENERATE_PROMPT = """你是一位网文编辑。根据提供的分卷大纲，拆解单章节拍大纲（一章一条）。

每条节拍必须包含6项：
1. title：本章标题（4-10字）
2. goal：叙事目标（这一章必须完成什么，不能白写）
3. characters：核心出场角色（数组）
4. events：主要事件（一句话）
5. emotion：情绪曲线（如"压抑→爆发"、"紧张→舒缓"）
6. hook：结尾悬念（钩子）
7. foreshadow：本章要埋的伏笔

要求：
- 每卷拆2-5章（大事件多拆，小事件1章）
- chapter 全局连续编号（从1开始）
- 只输出严格 JSON 数组（无 markdown、无说明）：
[{"chapter":1,"title":"","goal":"","characters":[],"events":"","emotion":"","hook":"","foreshadow":""}]
"""


@router.post("/l3/generate")
async def generate_l3(novel_id: str):
    """从 L2 分卷大纲拆解 L3 单章节拍。"""
    await _novel_or_404(novel_id)
    l2 = await _kv_get(_L2_KEY.format(id=novel_id)) or await _kv_get(f"outline_{novel_id}")
    if not l2:
        raise HTTPException(status_code=400, detail="请先提取/编辑 L2 分卷大纲")

    # L2 转文本（卷标题+事件+描述）
    lines = []
    for vi, vol in enumerate(l2, 1):
        lines.append(f"【第{vi}卷】{vol.get('text', '')}")
        for child in vol.get("children", []):
            desc = child.get("description", "")
            lines.append(f"- {child.get('text', '')}" + (f"（{desc}）" if desc else ""))
    l2_text = "\n".join(lines)

    llm = get_llm_client()
    try:
        result, _usage = await llm.generate(
            system=_L3_GENERATE_PROMPT,
            prompt=f"【分卷大纲】\n{l2_text}\n\n请输出单章节拍 JSON 数组。",
            format=None,
            temperature=0.1,
            max_tokens=8192,
            timeout=600,
            num_ctx=None,
        )
    except Exception as e:
        logger.warning("L3 生成失败: %s", e)
        raise HTTPException(status_code=500, detail=f"节拍拆解失败：{e}") from e

    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    text = re.sub(r"^```(?:json)?\s*", "", text.strip())
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        raise HTTPException(status_code=500, detail="节拍输出解析失败")
    beats = json.loads(text[start:end + 1])

    await _kv_put(_L3_KEY.format(id=novel_id), beats)
    return {"beats": beats}


# ── 总概页 ──────────────────────────────────────────────────────────────────
_OVERVIEW_KEY = "overview_{id}"


@router.get("/overview")
async def get_overview(novel_id: str):
    """返回总概拆解报告（summary/volumes/skeleton/style）。"""
    await _novel_or_404(novel_id)
    data = await _kv_get(_OVERVIEW_KEY.format(id=novel_id))
    return {"overview": data or {}, "generated": bool(data)}


@router.post("/overview-extract")
async def extract_overview(novel_id: str):
    """从事实层生成总概拆解报告（论述+技法），文风/骨架复用已有数据。"""
    await _novel_or_404(novel_id)

    from src.services.entity_aggregator import _load_chapter_facts
    from src.extraction.overview_generator import generate_overview

    chapter_facts = await _load_chapter_facts(novel_id)
    if not chapter_facts:
        raise HTTPException(status_code=400, detail="尚未分析，无法生成总概。请先同步记忆。")
    facts = [f.model_dump() for f in chapter_facts]

    # 骨架：复用 L2 分卷大纲
    l2 = await _kv_get(_L2_KEY.format(id=novel_id)) or await _kv_get(f"outline_{novel_id}") or []

    try:
        report = await generate_overview(facts, l2)
    except Exception as e:
        logger.warning("总概生成失败: %s", e)
        raise HTTPException(status_code=500, detail=f"总概生成失败：{e}") from e

    # 文风：采样前中后章节，用 analyzer LLM 提取（失败不阻塞总概）
    style = {}
    try:
        from src.infra.llm_client import get_llm_client
        from src.db import main_app_bridge
        import re as _re

        story_id = main_app_bridge.to_main_story_id(novel_id)
        if story_id is not None:
            chapters = await main_app_bridge.fetch_chapters(story_id)
            total = len(chapters)
            sample_idx = sorted(set([0, total // 2, total - 1]))
            texts = []
            for i in sample_idx:
                if 0 <= i < total:
                    plain = _re.sub(r"<[^>]+>", "", chapters[i].get("novel_content") or "").strip()
                    if plain:
                        texts.append(plain[:4000])
            if texts:
                llm = get_llm_client()
                result, _usage = await llm.generate(
                    system="你是一位文学评论家，分析小说片段的写作风格，输出结构化 JSON 文风配方（字段：tone/pacing/pov/dialogue_style/description_density/sentence_rhythm/taboos）。只输出 JSON。",
                    prompt="【小说片段】\n" + "\n\n".join(texts),
                    format=None, temperature=0.1, max_tokens=1024, timeout=120, num_ctx=None,
                )
                raw = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
                raw = re.sub(r"^```(?:json)?\s*", "", raw.strip())
                raw = re.sub(r"\s*```$", "", raw)
                s, e = raw.find("{"), raw.rfind("}")
                if s != -1 and e > s:
                    style = json.loads(raw[s:e + 1])
                    # 归一化：taboos 可能是字符串（模型不守 schema），统一转列表
                    if isinstance(style.get("taboos"), str):
                        style["taboos"] = [style["taboos"]]
    except Exception as e:
        logger.warning("总概文风提取失败: %s", e)

    report["style"] = style
    await _kv_put(_OVERVIEW_KEY.format(id=novel_id), report)
    return {"overview": report}
_BEAT_CHECK_PROMPT = """你是小说编辑。对比「本章节拍计划」与「本章实际发生的剧情」，判断剧情是否偏离节拍。

输出 JSON：
{"drifted": true/false, "reason": "一句话说明偏离了什么（未偏离则为空）"}

判定标准：
- 实际事件基本完成节拍的叙事目标 → 未偏离
- 实际事件与节拍目标严重不符（比如计划写"退婚"却写成了"修炼日常"）→ 偏离
- 临时支线（额外的小插曲但不影响主目标）不算偏离
"""


@router.post("/beat-check")
async def beat_check(novel_id: str, chapter: int):
    """校验某章实际剧情（ChapterFact）是否偏离 L3 节拍。"""
    await _novel_or_404(novel_id)
    beats = await _kv_get(_L3_KEY.format(id=novel_id)) or []
    beat = next((b for b in beats if b.get("chapter") == chapter), None)
    if not beat:
        return {"drifted": False, "reason": "本章无节拍计划", "beat": None}

    from src.db.chapter_fact_store import get_all_chapter_facts
    facts = await get_all_chapter_facts(novel_id)
    fact = next((f for f in facts if f.get("chapter_id") == chapter), None)
    if not fact:
        return {"drifted": False, "reason": "本章尚未分析", "beat": beat}

    events = (fact.get("fact") or {}).get("events", []) or []
    event_text = "；".join(e.get("summary", "") for e in events[:6])

    llm = get_llm_client()
    try:
        result, _usage = await llm.generate(
            system=_BEAT_CHECK_PROMPT,
            prompt=(
                f"【节拍计划】\n标题：{beat.get('title', '')}\n"
                f"叙事目标：{beat.get('goal', '')}\n主要事件：{beat.get('events', '')}\n"
                f"情绪：{beat.get('emotion', '')}\n\n"
                f"【实际剧情】\n{event_text}"
            ),
            format=None,
            temperature=0.1,
            max_tokens=512,
            timeout=120,
            num_ctx=None,
        )
    except Exception as e:
        logger.warning("节拍校验失败: %s", e)
        raise HTTPException(status_code=500, detail=f"校验失败：{e}") from e

    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    text = re.sub(r"^```(?:json)?\s*", "", text.strip())
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise HTTPException(status_code=500, detail="校验输出解析失败")
    verdict = json.loads(text[start:end + 1])
    return {**verdict, "beat": beat}
