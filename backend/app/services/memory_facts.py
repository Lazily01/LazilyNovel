"""作品事实服务：写作侧统一读写 analysis_engine 的事实层（ChapterFact 聚合）。

Graphiti 知识图谱栈已移除。本模块把 analysis_engine 的聚合结果适配成
写作侧（routers/analysis.py、conversation_tools、memory_inject、routers/graph.py）
需要的形状：

- get_story_world_state → {characters, foreshadowing, conflicts, recent_events}
- get_all_characters / get_character_relationships / get_foreshadowing / search_graph
- start_fact_extraction / get_active_extraction / cancel_fact_extraction
  → 写作侧「记忆同步」按钮背后的分析任务

数据源：
- analyzer_chapter_facts（每章 ChapterFact，分析任务产出）
- analyzer_entity_overrides（用户手动修正：别名归并、伏笔状态）
- 聚合逻辑复用 src.services.entity_aggregator / foreshadowing_service

运行环境：analysis_engine 与主应用同进程，src.* 导入路径统一由
app.core.analysis_engine.ensure_analysis_engine_importable 维护
（与 src.db.main_app_bridge 反向 import app.* 对称）。
"""
from __future__ import annotations

import asyncio
import hashlib
import re

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from app.core.logging import get_logger  # noqa: E402

logger = get_logger("services.memory_facts")

_PUNCT_RE = re.compile(r"[，。！？、；：\s\n,.!?;:'\"(){}\[\]【】《》“”‘’]")


# ─── 内部工具 ────────────────────────────────────────


async def _load_chapter_facts(
    novel_id: str,
    *,
    chapter_end: int | None = None,
    last_n: int | None = None,
):
    """加载作品 ChapterFact（按章节号排序；可按章号上限/最近 N 章裁剪）。

    chapter_end / last_n 下沉到 SQL：长书（数百章）全量加载 JSONB 事实
    每次写作都要跑，纯浪费（见 entity_aggregator._load_chapter_facts）。
    """
    from src.services.entity_aggregator import _load_chapter_facts as load

    return await load(novel_id, chapter_end=chapter_end, last_n=last_n)


async def get_chapter_participants(story_id: int, chapter_number: int) -> set[str]:
    """某章实际在场的人物名单（事实抽取结果，零 LLM）。

    出场纪律用：比"上章结尾1500字子串匹配"准——上章中段出场、结尾没点名
    的角色也会被覆盖。抽取未覆盖该章时返回空集（调用方回退文本匹配）。
    """
    try:
        # 只取本章事实：长书全量加载是纯浪费（事实按章入库，本章即是全集）
        facts = await _load_chapter_facts(str(story_id), chapter_end=chapter_number)
    except Exception as exc:
        logger.warning("章节出场角色读取失败（回退文本匹配）story=%s: %s", story_id, exc)
        return set()
    names: set[str] = set()
    for fact in facts:
        if getattr(fact, "chapter_id", None) == chapter_number:
            for c in getattr(fact, "characters", None) or []:
                nm = (getattr(c, "name", "") or "").strip()
                if len(nm) >= 2:
                    names.add(nm)
    return names


async def get_explicit_chapter_presence(story_id: int, chapter_number: int) -> set[str] | None:
    """Live-scene attendees from this chapter's explicit extraction field.

    None means unsynced or legacy facts did not classify presence; never infer
    attendance from a name mention, relationship, or recounted event.
    """
    if chapter_number <= 0:
        return None
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
    from src.db.database import async_session

    async with async_session() as session:
        payload = await session.scalar(
            select(AnalyzerChapterFact.fact_json)
            .join(
                AnalyzerChapter,
                (AnalyzerChapterFact.chapter_id == AnalyzerChapter.id)
                & (AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id),
            )
            .where(
                AnalyzerChapter.novel_id == str(story_id),
                AnalyzerChapter.chapter_num == chapter_number,
            )
        )
    if not isinstance(payload, dict) or not isinstance(payload.get("present_characters"), list):
        return None
    return {
        name.strip() for name in payload["present_characters"]
        if isinstance(name, str) and name.strip()
    }


async def get_character_event_history(
    story_id: int,
    names: list[str] | None = None,
    per_person: int = 3,
    chapter_end: int | None = None,
) -> list[dict]:
    """人物关键事件史（全作品通用，零 LLM）。

    聚合全书 high 重要性事件，按人物归组（每人最近 per_person 条，带章号）。
    写前锚点注入用：把「谁做过什么（死因/关键行动）」钉进上下文，
    防止张冠李戴（如把「林建国坠楼」安到另一个角色的父亲头上）。
    names：只关心这些角色（None = 全部角色）；失败返回 []。
    """
    try:
        # chapter_end 下沉 SQL：写前锚点只允许用已写章的事实（未来章无事实，
        # 但早期写作时长书全量加载是纯浪费）
        facts = await _load_chapter_facts(str(story_id), chapter_end=chapter_end)
    except Exception as exc:
        logger.warning("写前锚点事实读取失败 story=%s: %s", story_id, exc)
        return []
    name_set = {n.strip() for n in names if n and n.strip()} if names else None
    by_person: dict[str, list[str]] = {}
    seen_events: set[str] = set()
    for fact in facts:
        for ev in getattr(fact, "events", None) or []:
            if str(getattr(ev, "importance", "") or "") not in ("high", "major"):
                continue
            summary = (getattr(ev, "summary", "") or "").strip()
            if not summary:
                continue
            # 全局去重（2026-09-16）：一条多角色事件原先会出现在**每个**参与者名下
            # ——实测「许玉兰赶到五星桥安慰许三观」在 5 个角色下各来一遍，白占约
            # 250 字符的锚点配额，还会让模型以为许一乐也在场（张冠李戴的反面）。
            # 现在只归给第一个匹配到的参与者（通常即主语），且每人仍保留自己的
            # 独立事件。key 用「章号+摘要」而不是纯摘要：同摘要跨章复现仍各算一条。
            key = f"{getattr(fact, 'chapter_id', '')}|{summary}"
            if key in seen_events:
                continue
            hit = None
            for p in getattr(ev, "participants", None) or []:
                p = str(p).strip()
                if not p or p in ("未知", "旁白"):
                    continue
                if name_set is not None and p not in name_set:
                    continue
                hit = p
                break
            if hit is None:
                continue
            seen_events.add(key)
            by_person.setdefault(hit, []).append(
                f"第{getattr(fact, 'chapter_id', '')}章 {summary}"
            )
    out = [
        {"name": p, "events": evs[-per_person:]}
        for p, evs in sorted(by_person.items())
    ]
    return out


async def get_character_conditions(
    story_id: int,
    names: list[str] | None = None,
    chapter_end: int | None = None,
) -> list[dict]:
    """按章派生的人物处境状态（写前硬约束用，零 LLM）。

    从 chapter_facts 的逐章 appearance 取每个角色在 chapter_end 之前
    最近一次记录，**带章号来源**。2026-09-21 实测（story 69）：蓝图
    characters_state 是无章号的终局快照 —— 第 9 章的锚点里就写着
    「周天豪——判刑」（第 25 章才发生），早期章节泄未来、后期章节
    恒过期。人物状态的单一事实源是逐章事实，不是建书快照。

    同一文本连续多章只记起点章（「卧床」12→14 章记 12，写成「截至
    第12章」才知道这个状态已经持续多久）；文本变了开新段。
    返回 [{name, chapter, condition}]，失败返回 []。
    """
    try:
        facts = await _load_chapter_facts(str(story_id), chapter_end=chapter_end)
    except Exception as exc:
        logger.warning("人物状态事实读取失败 story=%s: %s", story_id, exc)
        return []
    name_set = {n.strip() for n in names if n and n.strip()} if names else None
    runs: dict[str, tuple[int, str]] = {}
    for fact in facts:
        ch = getattr(fact, "chapter_id", None)
        if ch is None:
            continue
        for c in getattr(fact, "characters", None) or []:
            nm = (getattr(c, "name", "") or "").strip()
            text = (getattr(c, "appearance", "") or "").strip()
            if not nm or not text or (name_set is not None and nm not in name_set):
                continue
            prev = runs.get(nm)
            if prev and prev[1] == text:
                continue  # 同一状态延续：起点章不变
            runs[nm] = (ch, text)
    return [
        {"name": nm, "chapter": ch, "condition": text}
        for nm, (ch, text) in runs.items()
    ]


def _split_query_terms(query: str) -> list[str]:
    """查询串 → 关键词列表（中文按标点/空白切，保留 2 字以上片段）。"""
    parts = [p for p in _PUNCT_RE.split(query or "") if len(p) >= 2]
    if not parts:
        q = (query or "").strip()
        if q:
            parts = [q]
    return parts[:8]


def _person_summary(profile: dict) -> str:
    """PersonProfile dict → 一句话摘要（给记忆注入/对话工具用）。"""
    bits: list[str] = []
    exps = profile.get("experiences") or []
    if exps:
        bits.append(exps[-1].get("summary", "").strip())
    rels = profile.get("relations") or []
    for r in rels[:3]:
        other = r.get("other_person", "")
        stages = r.get("stages") or []
        rtype = stages[-1].get("relation_type", "") if stages else ""
        if other and rtype:
            bits.append(f"与{other}：{rtype}")
    aliases = [a.get("name", "") for a in (profile.get("aliases") or []) if a.get("name")]
    if aliases:
        bits.append(f"别名：{'、'.join(aliases[:4])}")
    return "；".join(b for b in bits if b)


# ─── 记忆勘误（fact_correction override 层） ─────────────────
# 作者对自动抽取事实的修正，复用 analyzer_entity_overrides 覆盖层，
# 在读取函数内应用——下游写作注入（conversation_tools 锚点）立即生效。


async def _load_fact_corrections(novel_id: str) -> list[dict]:
    """加载该作品的全部勘误（override_type='fact_correction'，只保留有内容的）。"""
    from src.db import entity_override_store

    overrides = await entity_override_store.load_overrides(novel_id)
    return [
        o for o in overrides
        if o.get("override_type") == "fact_correction"
        and ((o.get("override_json") or {}).get("corrected_text") or "").strip()
    ]


async def list_fact_corrections(story_id: int) -> list[dict]:
    """勘误列表（前端展示用）。"""
    rows = await _load_fact_corrections(str(story_id))
    out = []
    for r in rows:
        key = r.get("override_key") or ""
        kind = "character" if key.startswith("char:") else "foreshadowing"
        out.append({
            "id": r.get("id"),
            "kind": kind,
            "key": key[5:] if key.startswith(("char:", "fs:")) else key,
            "corrected_text": (r.get("override_json") or {}).get("corrected_text", ""),
        })
    return out


async def save_fact_correction(story_id: int, kind: str, key: str, corrected_text: str) -> dict:
    """保存一条勘误：character → char:{name}，foreshadowing → fs:{uuid}（同 key upsert）。"""
    if kind not in ("character", "foreshadowing"):
        raise ValueError(f"不支持的勘误类型：{kind}")
    from src.db import entity_override_store
    from src.services.entity_aggregator import invalidate_cache

    prefix = "char:" if kind == "character" else "fs:"
    override_key = f"{prefix}{key.strip()}"
    if not key.strip():
        raise ValueError("勘误对象不能为空")
    await entity_override_store.save_override(
        novel_id=str(story_id),
        override_type="fact_correction",
        override_key=override_key,
        override_json={"kind": kind, "corrected_text": corrected_text.strip()},
    )
    invalidate_cache(str(story_id))
    return {"ok": True}


async def delete_fact_correction(story_id: int, override_id: int) -> bool:
    """删除一条勘误（恢复自动抽取的事实）。"""
    from src.db import entity_override_store
    from src.services.entity_aggregator import invalidate_cache

    ok = await entity_override_store.delete_override(str(story_id), override_id)
    invalidate_cache(str(story_id))
    return ok


def _apply_corrections_to_world(world: dict, corrections: list[dict]) -> dict:
    """把勘误覆盖应用到世界状态（纯函数：读取路径复用 + 单测直测）。

    character 勘误覆盖角色 summary；foreshadowing 勘误覆盖伏笔 summary。
    被覆盖的条目附加 corrected / correction_id 标记（前端展示修正态）。
    """
    for cor in corrections:
        key = cor.get("override_key") or ""
        corrected = (cor.get("override_json") or {}).get("corrected_text", "").strip()
        if not corrected:
            continue
        if key.startswith("char:"):
            name = key[5:]
            for ch in world.get("characters") or []:
                if ch.get("name") == name:
                    ch["summary"] = corrected
                    ch["corrected"] = True
                    ch["correction_id"] = cor.get("id")
                    break
        elif key.startswith("fs:"):
            fs_uuid = key[3:]
            for f in world.get("foreshadowing") or []:
                if f.get("uuid") == fs_uuid:
                    f["summary"] = corrected
                    f["corrected"] = True
                    f["correction_id"] = cor.get("id")
                    break
    return world


# ─── 世界状态 ────────────────────────────────────────


async def get_story_world_state(
    story_id: int,
    last_n: int | None = None,
    chapter_end: int | None = None,
    include_planned_foreshadowing: bool = True,
) -> dict:
    """聚合全书事实，返回写作侧消费的形状。

    characters: [{name, summary, attributes, properties}]
    foreshadowing: [{uuid, name, summary, attributes, properties, latest_status}]
    conflicts: [{fact}]
    recent_events: [{fact}]
    locations: [{name, type, parent, description, chapter}]

    last_n：只取最近 N 章的事实（写章锚点用，防 1200 章全量膨胀；
    老章节的人物/事件由蓝图伏笔与卷末归档承接，不靠全量扫描兜底）。

    chapter_end：**只取该章及之前的事实**（写第 N 章就传 N）。
    2026-09-16 补：此前只按 last_n 取「最近 100 章」，回改旧章时会把后面章节的
    伏笔/事件/人物状态一起注进去 —— AI 于是知道「未来」、会写出尚未发生的情节。
    同文件的 ``get_character_event_history`` 与 ``get_chapter_participants`` 一直
    是按章号切片的，这里是唯一漏掉的一处。
    """
    # A/B 实验观测件：B 组旗标命中 → 事实层返回空集（模拟无作品记忆）
    from app.services import ab_memory

    if ab_memory.memory_cut_enabled(story_id):
        ab_memory.log_event(
            story_id, "world_state_cut", last_n=last_n, chapter_end=chapter_end
        )
        return ab_memory.empty_world_state()
    novel_id = str(story_id)
    facts = await _load_chapter_facts(
        novel_id, last_n=last_n, chapter_end=chapter_end
    )
    ab_memory.log_event(
        story_id, "world_state_loaded", facts=len(facts),
        last_n=last_n, chapter_end=chapter_end,
    )

    people: dict[str, dict] = {}
    for fact in facts:
        for c in fact.characters:
            name = (c.name or "").strip()
            if not name:
                continue
            entry = people.setdefault(name, {
                "name": name,
                "summary": "",
                "abilities": [],
                "appearances": 0,
                "latest": "",
            })
            entry["appearances"] += 1
            for ab in c.abilities_gained:
                entry["abilities"].append(f"{ab.dimension or '能力'}：{ab.name}")
            if c.appearance:
                ap = c.appearance.strip()
                if ap:
                    # 保序累积而非覆盖：设定章种子（性格/动机）与后续章节抽取的
                    # 外貌/状态都要保留——此前直接赋值，第 1 章的外貌描写会把
                    # 圣经种子的角色设定整条顶掉（回归：story #94 沈确）。
                    if ap not in entry["summary"]:
                        entry["summary"] = f"{entry['summary']}；{ap}" if entry["summary"] else ap
                    entry["latest"] = ap  # current_state 语义：最新一次外貌/状态

    characters = []
    for name, e in people.items():
        parts = []
        if e["summary"]:
            parts.append(e["summary"])
        if e["abilities"]:
            parts.append("；".join(e["abilities"][:3]))
        summary = "；".join(parts)
        # 长篇防膨胀：累积摘要封顶（种子设定在最前，最不容易被截掉）
        summary = summary[:600]
        attrs = {
            "role_type": "",
            "personality": "",
            "motivation": "",
            "current_state": e["latest"] or e["summary"][:200],
            "appearance_count": e["appearances"],
        }
        characters.append({
            "name": name,
            "summary": summary,
            "attributes": attrs,
            "properties": attrs,
        })

    from src.services.foreshadowing_service import get_foreshadowing_list

    fs_raw = await get_foreshadowing_list(
        novel_id,
        include_planned=include_planned_foreshadowing,
        chapter_end=chapter_end,
    )
    latest_chapter = max((f.chapter_id for f in facts), default=0)
    foreshadowing = []
    for f in fs_raw:
        first_ch = f.get("first_chapter") or 0
        # 时间切片：回改旧章时，尚未埋下的伏笔不能出现（否则 AI 会写「未来」）。
        # 伏笔列表是全局的，不像 facts 那样被 chapter_end 过滤，得在这里单独拦。
        if chapter_end and first_ch and first_ch > chapter_end:
            continue
        # 注意用 `or` 而非 .get(k, default)：图谱侧 status 可能显式为 None，
        # 而 .get 的默认值只在「键不存在」时生效，会把 None 原样漏给下游。
        attrs = {"status": f.get("status") or "pending"}
        last_ch = f.get("last_chapter") or 0
        foreshadowing.append({
            "uuid": f.get("name", ""),
            "name": f.get("name", ""),
            "summary": f"第{f.get('first_chapter')}章埋下：{f.get('content') or f.get('name')}",
            "attributes": attrs,
            "properties": attrs,
            "latest_status": f.get("status") or "pending",
            "first_chapter": f.get("first_chapter"),
            "last_chapter": last_ch,
            # 年龄：距最新已分析章多久（记忆面板的色标用）
            "age_chapters": latest_chapter - last_ch if latest_chapter and last_ch else None,
        })

    # 兼容调用点：蓝图是规划，旧版还会按计划章号自动标「已收」；图谱事实状态不再被其覆盖。
    from app.services.foreshadow_sync import reconcile_with_blueprint

    foreshadowing = reconcile_with_blueprint(
        story_id, foreshadowing, chapter_end=chapter_end,
    )

    recent_events: list[dict] = []
    concepts: list[dict] = []
    seen_concepts: set[str] = set()
    conflict_map: dict[str, dict] = {}
    location_map: dict[str, dict] = {}
    for fact in facts:
        for rel in fact.relationships:
            if (rel.relation_type or "").strip() and "敌" in rel.relation_type or "冲突" in (rel.relation_type or ""):
                # 去重（2026-09-16）：同一对关系的同一类型，不同章会反复抽到
                #（实测「许三观与何小勇：情敌」连出两条，白占写作锚点配额）。
                # 后出现的覆盖先出现的 —— 「活跃冲突」要的是最新佐证。
                key = f"{rel.person_a}与{rel.person_b}：{rel.relation_type}"
                conflict_map[key] = {
                    "fact": key + (f"（{rel.evidence[:60]}）" if rel.evidence else ""),
                }
        for ev in fact.events:
            recent_events.append({
                "fact": f"第{fact.chapter_id}章：{ev.summary}"
                        + (f"（{ev.location}）" if ev.location else ""),
            })
        for c in fact.new_concepts:
            name = (c.name or "").strip()
            if not name or name in seen_concepts:
                continue
            seen_concepts.add(name)
            concepts.append({
                "name": name,
                "category": c.category or "",
                "definition": c.definition or "",
            })
        # 地点档案（2026-09-16 新增）：此前写作侧只有「事件括注里的地名」这一条
        # 隐式通道，没有「这个地名指哪里 / 属于哪」的档案 —— 「第二个大脑」缺了
        # 空间记忆这一维。同一地点跨章复现时，类型/父级/描述各取最有信息量的一条。
        for loc in fact.locations:
            nm = (loc.name or "").strip()
            if not nm:
                continue
            prev = location_map.get(nm) or {}
            desc = (loc.description or "").strip() or prev.get("description") or ""
            if len(prev.get("description") or "") > len(desc):
                desc = prev["description"]  # 长描述通常信息更全，别被后章的简短复述顶掉
            location_map[nm] = {
                "name": nm,
                "type": (loc.type or "").strip() or prev.get("type") or "",
                "parent": (loc.parent or "").strip() or prev.get("parent") or "",
                "description": desc,
                "chapter": fact.chapter_id,
            }

    recent_events.reverse()  # 最新在前

    # 记忆勘误：应用 fact_correction 覆盖层（作者修正优先于自动抽取）
    corrections = await _load_fact_corrections(novel_id)
    _apply_corrections_to_world(
        {"characters": characters, "foreshadowing": foreshadowing}, corrections
    )

    return {
        "characters": characters,
        "foreshadowing": foreshadowing,
        "conflicts": list(conflict_map.values())[:10],
        "recent_events": recent_events[:10],
        "concepts": concepts[:12],
        "locations": list(location_map.values())[:40],
    }


async def get_all_characters(story_id: int) -> list[dict]:
    """全部人物实体（含外观摘要），供「从作品记忆发现角色」使用。

    形状兼容旧图谱接口：{uuid, name, labels, summary, attributes}。
    """
    world = await get_story_world_state(story_id)
    out = []
    for c in world.get("characters") or []:
        out.append({
            "uuid": c.get("name", ""),
            "name": c.get("name", ""),
            "labels": ["Character"],
            "summary": c.get("summary", ""),
            "attributes": c.get("attributes", {}) or {},
        })
    return out


_HOSTILE_REL_TYPES = {"敌对", "情敌", "宿敌", "仇人", "对手"}
_INTIMATE_REL_TYPES = {
    "夫妻", "恋人", "爱慕", "父子", "母女", "母子", "父女",
    "兄弟", "姐妹", "兄妹", "姐弟", "祖孙", "叔侄", "师徒",
    "结拜兄弟", "朋友", "表亲", "血脉", "收养", "监护",
}


def _relation_state(stages: list[dict]) -> str:
    """从关系阶段序列推关系现状（零 LLM）：
    亲密 / 紧张 / 恶化 / 修复中 / 转变中 / 稳定。"""
    types = [str(s.get("relation_type") or "") for s in stages if s.get("relation_type")]
    if not types:
        return "未知"
    first, last = types[0], types[-1]
    if last in _HOSTILE_REL_TYPES:
        return "恶化" if first in _INTIMATE_REL_TYPES else "紧张"
    if first in _HOSTILE_REL_TYPES and last in _INTIMATE_REL_TYPES:
        return "修复中"
    if first != last:
        return "转变中"
    return "亲密" if last in _INTIMATE_REL_TYPES else "稳定"


async def get_character_relationships(story_id: int, name: str) -> list[dict]:
    """某人物的全部关系 → [{target_name, relation_type, state, fact}]。"""
    novel_id = str(story_id)
    from src.services.alias_resolver import build_alias_map
    from src.services.entity_aggregator import aggregate_person
    alias_map = await build_alias_map(novel_id)
    resolved = alias_map.get(name.strip(), name.strip())
    profile = await aggregate_person(novel_id, resolved)
    out = []
    for r in profile.relations:
        other = r.other_person
        stages = r.stages
        if not stages:
            continue
        latest = stages[-1]
        fact = f"{resolved}与{other}：{latest.relation_type}"
        if latest.evidence:
            fact += f"（{latest.evidence[:80]}）"
        out.append({
            "target_name": other,
            "relation_type": latest.relation_type,
            "state": _relation_state([s.model_dump() for s in stages]),
            "fact": fact,
        })
    return out


async def get_character_profile(
    story_id: int, name: str, *, chapter_end: int | None = None,
) -> dict | None:
    """单个角色的聚合档案 → {name, summary, properties, relationships}。"""
    # A/B 实验观测件：B 组旗标命中 → 角色档案返回 None
    from app.services import ab_memory

    if ab_memory.memory_cut_enabled(story_id):
        ab_memory.log_event(story_id, "char_profile_cut", name=name)
        return None
    novel_id = str(story_id)
    from src.services.alias_resolver import build_alias_map
    from src.services.entity_aggregator import aggregate_person

    alias_map = await build_alias_map(novel_id)
    resolved = alias_map.get(name.strip(), name.strip())
    profile = await aggregate_person(novel_id, resolved, chapter_end=chapter_end)
    d = profile.model_dump()

    props = {"personality": "", "motivation": "", "current_state": "", "role_type": ""}
    exps = d.get("experiences") or []
    if exps:
        props["current_state"] = (exps[-1].get("summary") or "").strip()

    relationships = []
    for r in d.get("relations") or []:
        stages = r.get("stages") or []
        if not stages:
            continue
        latest = stages[-1]
        relationships.append({
            "target_name": r.get("other_person", ""),
            "relation_type": latest.get("relation_type", ""),
            "state": _relation_state(stages),
            "fact": f"{resolved}与{r.get('other_person', '')}：{latest.get('relation_type', '')}"
                    + (f"（{latest.get('evidence', '')[:80]}）" if latest.get("evidence") else ""),
        })

    # 记忆勘误：作者修正优先于自动聚合的现状（写作锚点走此路径消费）
    summary = _person_summary(d)
    for cor in await _load_fact_corrections(novel_id):
        if (cor.get("override_key") or "") == f"char:{resolved}":
            corrected = (cor.get("override_json") or {}).get("corrected_text", "").strip()
            if corrected:
                props["current_state"] = corrected
                summary = corrected
            break

    return {
        "name": resolved,
        "summary": summary,
        "properties": props,
        "attributes": props,
        "relationships": relationships,
    }


# ─── 伏笔 ───────────────────────────────────────────


async def get_foreshadowing(
    story_id: int, *, include_planned: bool = True
) -> list[dict]:
    """伏笔列表（含手动状态覆盖）。形状兼容旧图谱接口。"""
    world = await get_story_world_state(
        story_id, include_planned_foreshadowing=include_planned
    )
    return world.get("foreshadowing") or []


def _align_transition_entries_to_list(entries: list[dict], listed: list[dict]) -> list[dict]:
    """展示投影：列表未确认回收的同名伏笔，流转也不能声称已收。"""
    pending_names = {
        item["name"] for item in listed
        if item.get("status") == "pending" and item.get("name")
    }
    pending_ids = {
        item["canonical_id"] for item in listed
        if item.get("status") == "pending" and item.get("canonical_id")
    }
    return [
        {**entry, "status": "pending"}
        if entry["status"] == "paid_off" and (entry["name"] in pending_names or entry.get("canonical_id") in pending_ids)
        else entry.copy()
        for entry in entries
    ]


async def get_foreshadowing_transitions(story_id: int) -> list[dict]:
    """伏笔状态流转 —— **从章节事实派生**，不读 `foreshadowing_transitions` 表。

    为什么派生而不是让抽取管线写入那张表（2026-09-20 对抗审查后定的方向）：

    - 那张表**恒空**且没有写入方（`foreshadowing_transitions_id_seq.last_value=91`
      说明它历史上被写过 91 行，写入方随被移除的 Graphiti/Neo4j 栈一起没了）；
    - 但**上游确实在产生可流转的事件**：全库 384 条记录实测有 10 条线程 / 11 次
      pending→paid_off 翻转（书 96 九次、书 71 两次，`extraction_system.txt` 规则 4/5
      明确要求「前序 pending 伏笔在本章被回应 → 标 paid_off 且**同名**」）；
    - 建第二份事实源与 `chapter_facts` 重叠，正是这个仓库反复吃过的亏。
      所以这里做**派生视图**：身份规则直接复用引擎那份（归一化名 + 包含 + Jaccard≥0.5），
      不再抄一遍（榜单上「多套实现互相覆盖」已经够多了）。

    返回按章号升序的流转事件：`{chapter, name, status, prev_status, kind}`。
    kind：`planted`（首次出现）/ `advanced`（同线程再次出现但状态未变）/ `paid_off`（状态变为回收）。
    """
    from app.core.analysis_engine import ensure_analysis_engine_importable

    try:
        ensure_analysis_engine_importable()
        from src.extraction.fact_validator._data import _GENERIC_PERSON_WORDS  # noqa: F401
        from src.services.foreshadowing_service import (
            _content_keywords,
            _jaccard,
            _normalize_fs_name,
        )
    except Exception as exc:  # noqa: BLE001 引擎不可用时不阻塞图谱接口
        logger.debug("伏笔流转派生跳过（引擎不可用）: %s", exc)
        return []

    try:
        import json as _json

        from sqlalchemy import text as _text

        from src.db.database import async_session

        async with async_session() as session:
            rows = (
                await session.execute(
                    _text(
                        "select c.chapter_num, f.fact_json from analyzer_chapter_facts f "
                        "join analyzer_chapters c on c.id = f.chapter_id "
                        "where c.novel_id = :n and c.chapter_num > 0 "
                        "order by c.chapter_num"
                    ),
                    {"n": str(story_id)},
                )
            ).all()
    except Exception as exc:  # noqa: BLE001
        logger.debug("伏笔流转派生失败 story=%s: %s", story_id, exc)
        return []

    # 按章收集伏笔条目
    entries: list[dict] = []
    for chapter_num, fact_json in rows:
        d = _json.loads(fact_json) if isinstance(fact_json, str) else fact_json
        for f in (d.get("foreshadowing") or []):
            nm = (f.get("name") or "").strip()
            if nm:
                entries.append({
                    "chapter": chapter_num,
                    "name": nm,
                    "status": (f.get("status") or "pending"),
                    "content": f.get("content") or "",
                })

    # 列表会把“同章首提即 paid_off”等无前章正文证据的模型判断降为 pending。
    # 流转也是展示视图，须复用列表最终状态；仅按精确名称投影，不猜相似票据身份。
    from src.services.foreshadowing_service import get_foreshadowing_list

    listed = await get_foreshadowing_list(str(story_id), include_planned=False)
    entries = _align_transition_entries_to_list(entries, listed)

    # 归并成线程：归一化名相等，或互为包含，或 content 关键词 Jaccard ≥ 0.5
    threads: list[dict] = []
    for e in entries:
        norm = _normalize_fs_name(e["name"])
        keywords = _content_keywords(e["content"])
        for t in threads:
            same = (
                t["norm"] == norm
                or norm in t["norm"] or t["norm"] in norm
                or _jaccard(keywords, t["keywords"]) >= 0.5
            )
            if same:
                t["items"].append(e)
                t["keywords"] |= keywords
                break
        else:
            threads.append({"norm": norm, "keywords": keywords, "items": [e]})

    # 逐线程出流转事件
    out: list[dict] = []
    for t in threads:
        prev_status: str | None = None
        for i, e in enumerate(t["items"]):
            if i == 0:
                kind = "planted"
            elif e["status"] != prev_status and e["status"] == "paid_off":
                kind = "paid_off"
            elif e["status"] != prev_status:
                kind = "changed"
            else:
                kind = "advanced"
            out.append({
                "chapter": e["chapter"],
                "name": e["name"],
                "canonical_id": f"{story_id}:{t['items'][0]['chapter']}:{t['norm']}",
                "status": e["status"],
                "prev_status": prev_status,
                "kind": kind,
            })
            prev_status = e["status"]
    out.sort(key=lambda x: (x["chapter"], x["name"]))
    return out


async def set_foreshadowing_status_manual(story_id: int, uuid: str, status: str) -> dict:
    """作者手动判定伏笔状态：写入覆盖层，聚合时优先于自动状态。

    同时回写蓝图对应条目；若蓝图冲突，覆盖层保留并向客户端报告部分成功。
    """
    novel_id = str(story_id)
    from src.db import entity_override_store
    from src.services.entity_aggregator import invalidate_cache

    await entity_override_store.save_override(
        novel_id=novel_id,
        override_type="foreshadowing_status",
        override_key=uuid,
        override_json={"status": status},
    )
    invalidate_cache(novel_id)

    from app.services.foreshadow_sync import sync_status_to_blueprint

    sync_status_to_blueprint(story_id, uuid, status)
    return {"ok": True, "old_status": None, "new_status": status}


# ─── 检索（文本匹配 ChapterFact，代替原语义检索） ────


async def search_graph(story_id: int, query: str, num_results: int = 20) -> dict:
    """在全书事实中做关键词匹配检索。

    返回 {nodes: [{name, summary, labels}], edges: [{fact}], episodes: [{name}]}，
    形状与原图谱检索兼容（memory_inject / conversation_tools 消费）。
    """
    # A/B 实验观测件：B 组旗标命中 → 检索返回空
    from app.services import ab_memory

    if ab_memory.memory_cut_enabled(story_id):
        ab_memory.log_event(story_id, "search_graph_cut", query=query[:60])
        return {"nodes": [], "edges": [], "episodes": []}
    novel_id = str(story_id)
    terms = _split_query_terms(query)
    if not terms:
        return {"nodes": [], "edges": [], "episodes": []}

    facts = await _load_chapter_facts(novel_id)

    def score(text: str) -> int:
        return sum(1 for t in terms if t in text)

    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    episodes: set[str] = set()

    for fact in facts:
        ch = fact.chapter_id
        for c in fact.characters:
            name = (c.name or "").strip()
            if not name:
                continue
            s = score(f"{name} {c.appearance or ''} {' '.join(a.name for a in c.abilities_gained)}")
            if s:
                nodes[name] = {"name": name, "summary": c.appearance or "", "labels": ["Character"], "_score": s}
        for rel in fact.relationships:
            text = f"{rel.person_a} {rel.person_b} {rel.relation_type} {rel.evidence or ''}"
            if score(text):
                edges.append({
                    "fact": f"{rel.person_a}与{rel.person_b}：{rel.relation_type}"
                            + (f"（{rel.evidence[:80]}）" if rel.evidence else ""),
                    "_score": score(text),
                })
        for ev in fact.events:
            text = f"{ev.summary} {ev.location or ''} {' '.join(ev.participants)}"
            if score(text):
                edges.append({"fact": f"第{ch}章：{ev.summary}", "_score": score(text)})
                episodes.add(f"第{ch}章")
        for fs in fact.foreshadowing:
            text = f"{fs.name} {fs.content}"
            if score(text):
                nodes[fs.name] = {
                    "name": fs.name,
                    "summary": fs.content or "",
                    "labels": ["Foreshadowing"],
                    "_score": score(text),
                }
                episodes.add(f"第{ch}章")
        for loc in fact.locations:
            text = f"{loc.name} {loc.description or ''}"
            if score(text):
                nodes[loc.name] = {"name": loc.name, "summary": loc.description or "", "labels": ["Location"], "_score": score(text)}

    sorted_nodes = sorted(nodes.values(), key=lambda n: -n["_score"])[:num_results]
    for n in sorted_nodes:
        n.pop("_score", None)
    sorted_edges = sorted(edges, key=lambda e: -e["_score"])[:num_results]
    for e in sorted_edges:
        e.pop("_score", None)

    return {
        "nodes": sorted_nodes,
        "edges": sorted_edges,
        "episodes": [{"name": ep} for ep in sorted(episodes)][:5],
    }


# ─── 记忆状态 / 同步任务 ─────────────────────────────


async def get_memory_status(story_id: int) -> dict:
    """记忆同步状态：仅把当前正文确实已完成抽取的章节报为已同步。"""
    novel_id = str(story_id)
    from app.core.database import SessionLocal
    from app.services.chapter_text import is_blank_chapter
    from shared.models.analyzer import AnalyzerAnalysisTask
    from shared.models.chapter import Chapter
    from src.db import chapter_store
    from src.db import analysis_task_store
    from src.services.entity_aggregator import get_all_entities
    from src.services.foreshadowing_service import get_foreshadowing_list

    chapters = await chapter_store.list_chapters(novel_id)
    completed = {c["chapter_num"] for c in chapters if c.get("analysis_status") == "completed"}
    synced: list[int] = []
    if completed:
        with SessionLocal() as db:
            rows = (
                db.query(
                    Chapter.chapter_number,
                    Chapter.novel_content,
                    Chapter.facts_content_hash,
                    Chapter.facts_task_id,
                    AnalyzerAnalysisTask.status,
                    AnalyzerAnalysisTask.chapter_start,
                    AnalyzerAnalysisTask.chapter_end,
                )
                .outerjoin(AnalyzerAnalysisTask, AnalyzerAnalysisTask.id == Chapter.facts_task_id)
                .filter(Chapter.story_id == story_id, Chapter.chapter_number.in_(completed))
                .all()
            )
        for row in rows:
            if is_blank_chapter(row.novel_content):
                continue
            if row.facts_content_hash is None and row.facts_task_id is None:
                # 兼容旧版或手动全书分析：当时不写章节同步账本。
                synced.append(row.chapter_number)
            elif (
                row.facts_content_hash == _chapter_facts_hash(row.novel_content)
                and row.facts_task_id
                and row.status in ("completed", "completed_with_errors")
                and row.chapter_start <= row.chapter_number <= row.chapter_end
            ):
                synced.append(row.chapter_number)
    entities = await get_all_entities(novel_id)
    fs = await get_foreshadowing_list(novel_id)
    chars = sum(1 for e in entities if e.type == "person")

    active_task = await _get_running_task(novel_id)
    latest = await analysis_task_store.get_latest_task(novel_id)
    latest_status = latest.get("status") if latest else None

    return {
        "built": bool(synced),
        "character_count": chars,
        "foreshadowing_count": len(fs),
        "total_entities": len(entities),
        "edge_count": 0,  # 关系走人物档案，不再单独计边
        "synced_chapter_numbers": synced,
        # paused 不算“分析中”：那是被搁置/崩溃恢复的死任务，不代表正在跑
        "analyzing": bool(active_task and active_task.get("status") == "running"),
        "task_status": (active_task or {}).get("status"),
        "last_status": latest_status,
    }


async def _get_running_task(novel_id: str) -> dict | None:
    from src.db import analysis_task_store

    return await analysis_task_store.get_running_task(novel_id)


async def start_fact_extraction(
    story_id: int,
    chapter_start: int | None = None,
    chapter_end: int | None = None,
    force: bool = False,
) -> tuple[str | None, str]:
    """启动事实抽取分析任务，返回 (task_id, error)。task_id 为 None 表示失败。"""
    novel_id = str(story_id)
    from src.db import chapter_store, novel_store
    from src.services.analysis_service import get_analysis_service

    # 主应用作品 → 确保 analyzer 镜像行（analyzer_novels 外键依赖），成功与否都要注册
    try:
        registered = await novel_store.ensure_novel_row(novel_id)
    except Exception as exc:
        return None, f"作品注册失败：{exc}"
    if not registered:
        return None, "作品未注册到分析引擎（未知作品）"

    # 作者规划回归世界观：圣经 → L1 总纲，大纲树 → L2 分卷（零 LLM 成本）
    await sync_author_plan_to_analyzer(story_id)

    chapters = await chapter_store.list_chapters(novel_id)
    if not chapters:
        return None, "没有可分析的章节"
    start = chapter_start or 1
    end = chapter_end or max(c["chapter_num"] for c in chapters)
    if start > end:
        return None, "无效的章节范围"

    service = get_analysis_service()
    try:
        task_id = await service.start(novel_id, start, end, force=force)
    except ValueError as exc:
        return None, str(exc)
    return task_id, ""


async def sync_author_plan_to_analyzer(story_id: int) -> None:
    """把作者上传的规划回归世界观（分析引擎四层大纲体系）。

    - 故事圣经 → L1 总纲：核心冲突/主角恐惧/世界观红线
    - 大纲树（story.plots）→ L2 分卷：卷级事件清单
    纯 KV 写入、零 LLM 成本；失败静默降级，不阻塞事实抽取。
    """
    novel_id = str(story_id)
    try:
        from app.core.database import SessionLocal
        from shared.models.story import Story
        from app.services import story_service
        from app.services.outline_service import parse_outline

        with SessionLocal() as db:
            bible = story_service.get_story_bible(db, story_id)
            story_row = db.get(Story, story_id)
            nodes = parse_outline(story_row.plots) if story_row else []

        # L1 总纲（只在圣经存在时写入）
        if bible:
            protagonist = bible.get("protagonist") or {}
            l1 = {
                "theme": "",
                "goal": str(protagonist.get("motivation") or protagonist.get("desire") or "")[:200],
                "fear": str(protagonist.get("fear") or "")[:200],
                "ending": "",
                "redlines": [str(r)[:300] for r in (bible.get("world_rules") or [])][:20],
                "conflict": str(bible.get("core_conflict") or "")[:300],
            }
            await _analyzer_kv_put(f"outline_l1_{novel_id}", l1)

        # L2 分卷（大纲树：卷节点 + 章子节点）
        volumes: list[dict] = []
        current: dict | None = None
        for n in nodes:
            if n.get("parentId") is None:
                current = {"text": str(n.get("text") or "").strip(), "description": "", "children": []}
                if current["text"]:
                    volumes.append(current)
            elif current is not None:
                name, _, summary = str(n.get("text") or "").partition("：")
                current["children"].append({
                    "text": name.strip() or str(n.get("text") or "").strip(),
                    "description": summary.strip()[:200],
                    "children": [],
                })
        if volumes:
            await _analyzer_kv_put(f"outline_l2_{novel_id}", volumes)
    except Exception as exc:
        logger.warning("作者规划同步到世界观失败 story=%s: %s", story_id, exc)


async def _analyzer_kv_put(key: str, value: object) -> None:
    """写分析引擎 KV（analyzer_app_settings），与 outline_routes._kv_put 同构。"""
    import json as _json

    from sqlalchemy import text

    from src.db.database import async_session

    async with async_session() as session:
        await session.execute(
            text(
                "INSERT INTO analyzer_app_settings (key, value) VALUES (:k, :v) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
            ),
            {"k": key, "v": _json.dumps(value, ensure_ascii=False)},
        )
        await session.commit()


async def get_active_extraction(story_id: int) -> dict | None:
    """当前进行中的分析任务 → {task_id, status, current_chapter, chapter_start, chapter_end}。"""
    task = await _get_running_task(str(story_id))
    if not task:
        return None
    return {
        "task_id": task["id"],
        "status": task["status"],
        "current_chapter": task.get("current_chapter") or 0,
        "chapter_start": task.get("chapter_start") or 0,
        "chapter_end": task.get("chapter_end") or 0,
    }


async def get_extraction_task(task_id: str) -> dict | None:
    from src.db import analysis_task_store

    return await analysis_task_store.get_task(task_id)


async def cancel_fact_extraction(task_id: str) -> bool:
    """取消分析任务。"""
    from src.services.analysis_service import get_analysis_service

    try:
        await get_analysis_service().cancel(task_id)
        return True
    except ValueError:
        return False


async def resume_fact_extraction(task_id: str) -> bool:
    """恢复被暂停的分析任务（服务重启等导致 paused 的死任务从断点续跑）。"""
    from src.services.analysis_service import get_analysis_service

    try:
        await get_analysis_service().resume(task_id)
        return True
    except ValueError:
        return False


# ─── 单章事实同步：写完/改完一章的唯一入口（2026-09-22）───────────────
#
# 此前有两套各自实现、且都在无条件重抽的路径：
#   - 保存正文接口（routers/chapters.py）：每次保存都起抽取任务，连内容没变
#     的重复保存也一样（同一章相邻两行代码就能判出内容没变）。
#   - 写章收尾（conversation_tools/writing/_commit.py）：自己判 active、自己挂
#     等待者，重复实现一份。
# 实测代价（书 118，9 章）：同一章被抽 2~7 次，单次 12~51s、约 1.4 万 token。
# 引擎侧的「跳过已完成章节」在 force=True（重写要重抽，语义本身正确）时被绕过，
# 所以去重只能由这一层记住「哪一版正文已经抽过」——即 chapters 的
# facts_content_hash / facts_task_id 两列（见 alembic f1a4c8e2b7d3）。


def _chapter_facts_hash(novel_content: str | None) -> str:
    """正文指纹：与引擎实际喂给模型的文本同源（剥 HTML + 抹平空白差异）。

    抹掉全部空白是刻意的：HTML 重新序列化（<p> 前后换行、缩进）会变，但那是表示
    差异而非内容差异，不该按重写重新掏一次抽取的钱。
    """
    from src.db.main_app_bridge import html_to_plain

    text = re.sub(r"\s+", "", html_to_plain(novel_content or ""))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _read_chapter_sync_state(story_id: int, chapter_number: int) -> tuple[str | None, str | None, str | None]:
    """→ (novel_content, facts_content_hash, facts_task_id)；章节不存在时全 None。"""
    from app.core.database import SessionLocal
    from shared.models.chapter import Chapter

    with SessionLocal() as db:
        row = (
            db.query(
                Chapter.novel_content,
                Chapter.facts_content_hash,
                Chapter.facts_task_id,
            )
            .filter(
                Chapter.story_id == story_id,
                Chapter.chapter_number == chapter_number,
            )
            .first()
        )
    return (row[0], row[1], row[2]) if row else (None, None, None)


def _write_chapter_sync_state(
    story_id: int,
    chapter_number: int,
    *,
    content_hash: str | None,
    task_id: str | None,
) -> None:
    """记下「这一版正文已交给哪个任务抽取」。

    先记账再抽取，是为了让同一版正文的后续保存立刻短路（抽取要 12~36s，期间作者
    可能已保存好几次）。记账不代表抽取成功——任务结局由 facts_task_id 现查现判，
    失败/中断/被放弃都不认账。
    """
    from app.core.database import SessionLocal
    from shared.models.chapter import Chapter

    try:
        with SessionLocal() as db:
            row = (
                db.query(Chapter)
                .filter(
                    Chapter.story_id == story_id,
                    Chapter.chapter_number == chapter_number,
                )
                .first()
            )
            if row is None:
                return
            row.facts_content_hash = content_hash
            row.facts_task_id = task_id
            db.commit()
    except Exception as exc:  # noqa: BLE001 记账失败只影响去重，不影响主流程
        logger.debug("事实同步记账失败 story=%s ch=%s: %s", story_id, chapter_number, exc)


async def _extraction_covers_chapter(story_id: int, task_id: str, chapter_number: int) -> bool:
    """那次任务是否真的把这一章抽完了（失败/中断/被取消都不算）。"""
    try:
        task = await get_extraction_task(task_id)
    except Exception as exc:  # noqa: BLE001 查不到就不认账，宁可重抽
        logger.debug("任务状态查询失败 task=%s: %s", task_id, exc)
        return False
    if not task:
        return False
    if str(task.get("status") or "") not in ("completed", "completed_with_errors"):
        return False
    start = int(task.get("chapter_start") or 0)
    end = int(task.get("chapter_end") or 0)
    if not (start <= chapter_number <= end):
        return False
    # 任务整体成功 ≠ 本章成功：completed_with_errors 时失败章要重抽
    try:
        from src.db import chapter_store

        chapter = await chapter_store.get_chapter_content(str(story_id), chapter_number)
    except Exception as exc:  # noqa: BLE001
        logger.debug("章节分析状态查询失败 ch=%s: %s", chapter_number, exc)
        return False
    return str((chapter or {}).get("analysis_status") or "") in ("completed", "done")


async def _deferred_sync_chapter_facts(story_id: int, chapter_number: int) -> None:
    """等当前抽取任务结束后补抽该章（最多等 15 分钟）。

    写章时若已有抽取任务在跑，事实同步会把该章标记回 pending 并返回 —— 此前没有
    任何人再处理它（实测书 101 第 2~4 章因此从未抽取，记忆链从第 1 章起冻住）。
    """
    for _ in range(45):  # 45 × 20s = 15 分钟
        await asyncio.sleep(20)
        try:
            active = await get_active_extraction(story_id)
        except Exception:  # noqa: BLE001
            active = None
        if active:
            continue
        action, detail = await sync_chapter_facts(story_id, chapter_number, allow_defer=False)
        logger.info("延迟补抽第%s章 story=%s → %s %s", chapter_number, story_id, action, detail)
        if action != "deferred":
            return
    logger.warning("延迟补抽放弃（抽取任务长时间占用）story=%s ch=%s", story_id, chapter_number)


async def _clear_chapter_memory(story_id: int, chapter_number: int) -> int:
    """Remove superseded facts and vectors before another extraction can use them."""
    from src.db import chapter_store
    from src.services import embedding_service, entity_aggregator
    from src.services.foreshadowing_service import invalidate_fs_cache
    from app.services.conversation_tools.cache import _invalidate_story_cache

    deleted = await chapter_store.delete_chapter_facts(str(story_id), [chapter_number])
    await embedding_service.delete_chapter_vectors(str(story_id), chapter_number)
    invalidate_fs_cache(str(story_id))
    entity_aggregator.invalidate_cache(str(story_id))
    _invalidate_story_cache(story_id)
    return deleted


async def sync_chapter_facts(
    story_id: int,
    chapter_number: int,
    *,
    allow_defer: bool = True,
) -> tuple[str, str]:
    """让第 chapter_number 章的事实与它的正文对齐；已经对齐过就什么都不做。

    写完/改完一章的**唯一**入口（保存接口、写作流水线、重写、修复都走这里）。
    返回 (action, detail)：
        skip_missing   章节不存在
        skip_blank     空章不抽（无正文时 LLM 会抽提示词里的示例）
        skip_unchanged 这一版正文已抽过，且那次抽取确实成功 → 省下一次抽取
        started        已起抽取任务
        deferred       已有任务在跑 → 标记 pending 并挂等待者，稍后补抽
        failed         起任务失败（记账不写 hash，下次仍会重试）
    """
    content, recorded_hash, recorded_task = _read_chapter_sync_state(story_id, chapter_number)
    if content is None:
        return "skip_missing", "章节不存在"

    from app.services.chapter_text import is_blank_chapter

    if is_blank_chapter(content):
        # 清空正文不能只跳过抽取：旧 ChapterFact 和章节向量仍会被写作记忆召回。
        # 同时清除抽取指纹，否则重写回旧正文时会误以为那次任务仍覆盖本章。
        try:
            deleted = await _clear_chapter_memory(story_id, chapter_number)
            _write_chapter_sync_state(story_id, chapter_number, content_hash=None, task_id=None)
        except Exception as exc:
            logger.warning("空章旧记忆清理失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
            return "failed", str(exc)

        # 若旧正文的抽取还在跑，它可能晚于本次清理落库；任务结束后再清一次。
        try:
            active = await get_active_extraction(story_id)
        except Exception as exc:
            logger.debug("空章活动任务查询失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
            active = None
        if active:
            if not allow_defer:
                return "deferred", f"仍有任务在跑（{active.get('task_id')}）"
            from app.core.background import spawn

            spawn(
                _deferred_sync_chapter_facts(story_id, chapter_number),
                name=f"deferred-clear-facts-{chapter_number}",
            )
            return "deferred", f"已清除 {deleted} 条旧事实，待任务结束后复核"
        logger.info("空章旧记忆已清理 story=%s ch=%s facts=%s", story_id, chapter_number, deleted)
        return "skip_blank", f"空章不抽取，已清除 {deleted} 条旧事实"

    content_hash = _chapter_facts_hash(content)
    covered = False
    if recorded_hash == content_hash and recorded_task:
        covered = await _extraction_covers_chapter(story_id, recorded_task, chapter_number)
        if covered:
            logger.info(
                "事实同步跳过（正文未变，已由 task=%s 抽取）story=%s ch=%s",
                recorded_task, story_id, chapter_number,
            )
            return "skip_unchanged", f"正文未变，已由 task={recorded_task} 抽取"

    if recorded_hash is not None and (
        recorded_hash != content_hash or (recorded_task and not covered)
    ):
        try:
            deleted = await _clear_chapter_memory(story_id, chapter_number)
            logger.info("旧章节事实已失效 story=%s ch=%s facts=%s", story_id, chapter_number, deleted)
        except Exception as exc:
            logger.warning("旧章节事实清理失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
            return "failed", str(exc)

    try:
        active = await get_active_extraction(story_id)
    except Exception as exc:  # noqa: BLE001 查不到就按「没有任务在跑」处理
        logger.debug("活动任务查询失败 story=%s: %s", story_id, exc)
        active = None

    if active:
        if not allow_defer:
            return "deferred", f"仍有任务在跑（{active.get('task_id')}）"
        try:
            from src.db import analysis_task_store

            await analysis_task_store.update_chapter_analysis_status(
                str(story_id), chapter_number, "pending"
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("标记 pending 失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
        # 记账但不记 task：这一版正文还没人抽，等待者补抽时不会误判为已抽过
        _write_chapter_sync_state(
            story_id, chapter_number, content_hash=content_hash, task_id=None
        )
        from app.core.background import spawn

        spawn(
            _deferred_sync_chapter_facts(story_id, chapter_number),
            name=f"deferred-extract-{chapter_number}",
        )
        return "deferred", f"已有任务在跑（{active.get('task_id')}），已挂等待者"

    if recorded_hash == content_hash and recorded_task is None:
        # 编辑期间旧任务可能在首次清理后才写完向量；等它结束再清一次，
        # 然后才允许新版任务开始，避免旧实体被语义检索召回。
        try:
            await _clear_chapter_memory(story_id, chapter_number)
        except Exception as exc:
            logger.warning("延迟补抽前清理失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
            return "failed", str(exc)

    try:
        task_id, err = await start_fact_extraction(
            story_id, chapter_start=chapter_number, chapter_end=chapter_number, force=True
        )
    except Exception as exc:  # noqa: BLE001 抽取失败不阻塞主流程
        logger.warning("章节 %s 事实抽取失败 story=%s: %s", chapter_number, story_id, exc)
        return "failed", str(exc)

    if not task_id:
        logger.info("章节 %s 事实抽取未起任务 story=%s: %s", chapter_number, story_id, err)
        return "failed", err or "未起任务"

    _write_chapter_sync_state(
        story_id, chapter_number, content_hash=content_hash, task_id=task_id
    )
    return "started", f"task={task_id}"


async def recover_interrupted_fact_syncs() -> int:
    """Resume only tracked chapters left unsynced by an interrupted process."""
    from sqlalchemy import String, and_, cast, or_

    from app.core.database import SessionLocal
    from app.services.chapter_text import is_blank_chapter
    from shared.models.analyzer import (
        AnalyzerAnalysisTask,
        AnalyzerChapter,
        AnalyzerChapterEmbedding,
        AnalyzerChapterFact,
    )
    from shared.models.chapter import Chapter

    with SessionLocal() as db:
        rows = (
            db.query(
                Chapter.story_id,
                Chapter.chapter_number,
                Chapter.novel_content,
                Chapter.facts_content_hash,
                Chapter.facts_task_id,
                AnalyzerAnalysisTask.status,
                AnalyzerAnalysisTask.chapter_start,
                AnalyzerAnalysisTask.chapter_end,
                AnalyzerChapter.analysis_status,
            )
            .outerjoin(AnalyzerAnalysisTask, AnalyzerAnalysisTask.id == Chapter.facts_task_id)
            .outerjoin(
                AnalyzerChapter,
                and_(
                    AnalyzerChapter.novel_id == cast(Chapter.story_id, String),
                    AnalyzerChapter.chapter_num == Chapter.chapter_number,
                ),
            )
            .outerjoin(
                AnalyzerChapterFact,
                and_(
                    AnalyzerChapterFact.novel_id == AnalyzerChapter.novel_id,
                    AnalyzerChapterFact.chapter_id == AnalyzerChapter.id,
                ),
            )
            .outerjoin(
                AnalyzerChapterEmbedding,
                and_(
                    AnalyzerChapterEmbedding.novel_id == cast(Chapter.story_id, String),
                    AnalyzerChapterEmbedding.chapter_num == Chapter.chapter_number,
                ),
            )
            .filter(or_(
                Chapter.facts_content_hash.isnot(None),
                AnalyzerChapterFact.id.isnot(None),
                AnalyzerChapterEmbedding.novel_id.isnot(None),
            ))
            .all()
        )

    pending: list[tuple[int, int]] = []
    for row in rows:
        blank = is_blank_chapter(row.novel_content)
        changed = (
            row.facts_content_hash is not None
            and row.facts_content_hash != _chapter_facts_hash(row.novel_content)
        )
        if row.status == "paused":
            # 用户主动暂停与崩溃恢复后的暂停不能混为一谈。保留任务供继续，
            # 但正文已变/已清空时先移走旧记忆，防止写作侧召回过期事实。
            if blank or changed:
                try:
                    await _clear_chapter_memory(row.story_id, row.chapter_number)
                    if blank:
                        _write_chapter_sync_state(
                            row.story_id, row.chapter_number,
                            content_hash=None, task_id=None,
                        )
                    else:
                        from src.db import analysis_task_store

                        await analysis_task_store.update_chapter_analysis_status(
                            str(row.story_id), row.chapter_number, "pending"
                        )
                        _write_chapter_sync_state(
                            row.story_id, row.chapter_number,
                            content_hash=_chapter_facts_hash(row.novel_content),
                            task_id=row.facts_task_id,
                        )
                except Exception as exc:
                    logger.warning(
                        "暂停任务的旧事实清理失败 story=%s ch=%s: %s",
                        row.story_id, row.chapter_number, exc,
                    )
            continue
        task_covers = (
            row.facts_task_id
            and row.status in ("completed", "completed_with_errors")
            and row.chapter_start <= row.chapter_number <= row.chapter_end
            and row.analysis_status in ("completed", "done")
        )
        if (
            blank
            or (
                row.facts_content_hash is not None
                and (
                    changed
                    or not task_covers
                )
            )
        ):
            pending.append((row.story_id, row.chapter_number))

    for story_id, chapter_number in pending:
        action, detail = await sync_chapter_facts(story_id, chapter_number)
        logger.info("启动事实恢复 story=%s ch=%s → %s %s", story_id, chapter_number, action, detail)

    return len(pending)
