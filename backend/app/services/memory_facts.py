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
import json
import re

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()

from app.core.logging import get_logger  # noqa: E402

logger = get_logger("services.memory_facts")

_CHANGED_MEMORY_STORIES = "changed_chapter_memory_stories"


def _invalidate_story_memory_cache(story_id: int) -> None:
    """正文提交后立即移除派生缓存，不等待后台抽取或删除作者数据。"""
    from src.services.entity_aggregator import invalidate_cache
    from app.services.conversation_tools.cache import _invalidate_story_cache

    invalidate_cache(str(story_id))
    _invalidate_story_cache(story_id)


@event.listens_for(Session, "before_flush")
def _remember_changed_chapter_memory(session, flush_context, instances) -> None:
    from shared.models.chapter import Chapter

    for chapter in set(session.new) | set(session.dirty) | set(session.deleted):
        if not isinstance(chapter, Chapter):
            continue
        state = inspect(chapter)
        changed = (
            chapter in session.new or chapter in session.deleted
            or state.attrs.novel_content.history.has_changes()
            or state.attrs.chapter_number.history.has_changes()
            or state.attrs.story_id.history.has_changes()
        )
        if not changed:
            continue
        # 已经参与事实同步的章节，正文真变化时与正文同事务留下待同步标记。
        # 不给首次导入/auto_sync=False 的写入自行开启付费抽取。
        if state.attrs.novel_content.history.has_changes() and (
            chapter.facts_content_hash is not None or chapter.facts_task_id is not None
        ):
            history = state.attrs.novel_content.history
            old_content = history.deleted[0] if history.deleted else None
            if _chapter_facts_hash(old_content) != _chapter_facts_hash(chapter.novel_content):
                from shared.models.chapter import FACTS_SYNC_PENDING_HASH

                chapter.facts_content_hash = FACTS_SYNC_PENDING_HASH
        stories = session.info.setdefault(_CHANGED_MEMORY_STORIES, set())
        if chapter.story_id is not None:
            stories.add(chapter.story_id)
        stories.update(state.attrs.story_id.history.deleted)


@event.listens_for(Session, "after_commit")
def _invalidate_committed_chapter_memory(session) -> None:
    # SAVEPOINT 的提交尚不是正文提交；保留集合直到最外层事务提交。
    if session.in_nested_transaction():
        return
    for story_id in session.info.pop(_CHANGED_MEMORY_STORIES, set()):
        try:
            _invalidate_story_memory_cache(story_id)
        except Exception as exc:
            # 正文已提交，缓存清理失败不能把保存响应改成失败。
            logger.warning("正文提交后的记忆缓存清理失败 story=%s: %s", story_id, exc)


@event.listens_for(Session, "after_soft_rollback")
def _discard_rolled_back_chapter_memory(session, previous_transaction) -> None:
    if previous_transaction.parent is None:
        session.info.pop(_CHANGED_MEMORY_STORIES, None)


def _is_current_character_state(fact, character) -> bool:
    """新记录按叙事时层判断；旧记录只沿用明确在场的状态。"""
    if fact.chapter_id <= 0:
        return False  # 人设种子有独立写作注入渠道，不是已发生章节状态。
    frame = getattr(character, "appearance_frame", None)
    if frame is not None:
        if frame != 'current' or not (character.appearance_evidence or '').strip():
            return False
        from src.extraction.semantic_review import is_reviewed_projection, verdict_for
        if is_reviewed_projection(fact):
            # Directly verified current custody/injury/death can be narrated
            # off scene. Attendance and current condition are different claims.
            return verdict_for(fact, 'state', character.appearance, character.appearance_evidence,
                               character.name, narrative_frame='current') == 'supported'
        return character.name in (fact.present_characters or [])
    return character.name in (fact.present_characters or [])

_PUNCT_RE = re.compile(r"[，。！？、；：\s\n,.!?;:'\"(){}\[\]【】《》“”‘’]")

# 事件叙事时层的注入标记（CB-02）：梦境/回忆/转述/计划不是当前现实，
# 检索输出必须保留这层归属，否则对话会把「梦见/听说」当成「发生」。
_EVENT_FRAME_LABELS = {
    "flashback": "回忆",
    "reported": "转述",
    "dream": "梦境",
    "planned": "计划",
    "unknown": "时层待核",
}


def _event_frame_prefix(frame: str | None) -> str:
    if frame == "current":
        return ""
    return f"【{_EVENT_FRAME_LABELS.get(frame or '', '时层待核')}】"


# ─── 内部工具 ────────────────────────────────────────


async def _load_chapter_facts(
    novel_id: str,
    *,
    chapter_end: int | None = None,
    last_n: int | None = None,
    verified_only: bool = False,
):
    """加载作品 ChapterFact（按章节号排序；可按章号上限/最近 N 章裁剪）。

    chapter_end / last_n 下沉到 SQL：长书（数百章）全量加载 JSONB 事实
    每次写作都要跑，纯浪费（见 entity_aggregator._load_chapter_facts）。
    """
    from src.services.entity_aggregator import _load_chapter_facts as load

    return await load(novel_id, chapter_end=chapter_end, last_n=last_n,
                      **({"verified_only": True} if verified_only else {}))


async def get_chapter_participants(story_id: int, chapter_number: int, *, verified_only: bool = False) -> set[str]:
    """某章实际在场的人物名单（事实抽取结果，零 LLM）。

    出场纪律用：比"上章结尾1500字子串匹配"准——上章中段出场、结尾没点名
    的角色也会被覆盖。抽取未覆盖该章时返回空集（调用方回退文本匹配）。
    """
    try:
        # 只取本章事实：长书全量加载是纯浪费（事实按章入库，本章即是全集）
        facts = await _load_chapter_facts(str(story_id), chapter_end=chapter_number,
            **({"verified_only": True} if verified_only else {}))
    except Exception as exc:
        logger.warning("章节出场角色读取失败（回退文本匹配）story=%s: %s", story_id, exc)
        return set()
    names: set[str] = set()
    for fact in facts:
        if getattr(fact, "chapter_id", None) == chapter_number:
            covered = await _covered_chapter_groups(fact, story_id, chapter_number)
            for name in fact.present_characters or []:
                nm = name.strip()
                if len(nm) >= 2 and name not in covered:
                    names.add(nm)
    return names


async def _covered_chapter_groups(fact, story_id: int, chapter_number: int) -> set[str]:
    if not any(proof.kind == 'group_coverage' for proof in fact.semantic_reviews or []):
        return set()
    from src.extraction.local_participants import covered_groups
    from src.services.foreshadowing_service import _load_source_texts
    texts = await _load_source_texts(str(story_id), {chapter_number})
    return covered_groups(fact, texts.get(chapter_number, ''))


async def get_explicit_chapter_presence(story_id: int, chapter_number: int) -> set[str] | None:
    """Live-scene attendees from this chapter's explicit extraction field.

    None means unsynced or legacy facts did not classify presence; never infer
    attendance from a name mention, relationship, or recounted event.
    """
    if chapter_number <= 0:
        return None
    fact = await get_chapter_memory_fact(story_id, chapter_number)
    if fact is None or not fact.source_digest or fact.present_characters is None:
        return None
    covered = await _covered_chapter_groups(fact, story_id, chapter_number)
    return {name.strip() for name in fact.present_characters if name.strip() and name not in covered}


async def get_chapter_memory_fact(story_id: int, chapter_number: int):
    """读取本章完整且正文版本仍匹配的事实；旧版本没有指纹，不能声称已同步。"""
    facts = await _load_chapter_facts(str(story_id), chapter_end=chapter_number, last_n=1)
    return next((fact for fact in facts if fact.chapter_id == chapter_number), None)


async def get_character_event_history(
    story_id: int,
    names: list[str] | None = None,
    per_person: int = 3,
    chapter_end: int | None = None,
    *,
    verified_only: bool = False,
) -> list[dict]:
    """人物关键事件史（全作品通用，零 LLM）。

    聚合全书 high 重要性事件，按人物归组（每人最近 per_person 条，带章号）。
    写前锚点注入用：把「谁做过什么（死因/关键行动）」钉进上下文，
    防止张冠李戴（如把「林建国坠楼」安到另一个角色的父亲头上）。
    names：只关心这些角色（None = 全部角色）；失败返回 []。
    """
    name_set = {n.strip() for n in names if n and n.strip()} if names is not None else None
    if name_set is not None and not name_set:
        return []
    try:
        # chapter_end 下沉 SQL：写前锚点只允许用已写章的事实（未来章无事实，
        # 但早期写作时长书全量加载是纯浪费）
        facts = await _load_chapter_facts(str(story_id), chapter_end=chapter_end,
            **({'verified_only': True} if verified_only else {}))
    except Exception as exc:
        logger.warning("写前锚点事实读取失败 story=%s: %s", story_id, exc)
        return []
    by_person: dict[str, list[str]] = {}
    seen_events: set[str] = set()
    for fact in facts:
        from src.extraction.semantic_review import is_usable_projection
        if verified_only and (fact.chapter_id <= 0 or not fact.source_digest or not is_usable_projection(fact)):
            continue
        for ev in getattr(fact, "events", None) or []:
            if str(getattr(ev, "importance", "") or "") not in ("high", "major"):
                continue
            summary = (getattr(ev, "summary", "") or "").strip()
            if summary:
                summary = _event_frame_prefix(ev.narrative_frame) + summary
            if not summary:
                continue
            # One action anchor belongs to its explicit actor. Shared events
            # remain available through recent events/timeline; their unordered
            # participants cannot identify who performed the action.
            key = f"{getattr(fact, 'chapter_id', '')}|{summary}"
            if key in seen_events:
                continue
            hit = ev.actor
            # participants is unordered. A legacy unknown actor cannot be
            # assigned to its first participant as a personal action anchor.
            if not hit or hit in ("未知", "旁白") or (name_set is not None and hit not in name_set):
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


async def get_character_snapshot(story_id: int, name: str, *, chapter_end: int | None = None) -> dict:
    """按事实类型投影人物快照，不把名字提及、关系或事件冒充出场/伏笔。"""
    from src.services.alias_resolver import build_alias_map
    from src.services.foreshadowing_service import get_foreshadowing_list

    novel_id = str(story_id)
    bound = {"chapter_end": chapter_end} if chapter_end is not None else {}
    alias_map = await build_alias_map(novel_id, **bound)
    resolved = alias_map.get(name.strip(), name.strip())
    facts = [fact for fact in await _load_chapter_facts(novel_id, **bound)
             if fact.chapter_id > 0 and fact.source_digest]
    last_chapter = None
    last_appearance = ""
    for fact in reversed(facts):
        if resolved not in (fact.present_characters or []):
            continue
        last_chapter = fact.chapter_id
        for character in fact.characters:
            if character.name == resolved and _is_current_character_state(fact, character):
                from src.extraction.semantic_review import is_usable_projection
                last_appearance = (character.appearance or "").strip() if is_usable_projection(fact) else character.appearance_evidence.strip()
                break
        break

    relationships = await get_character_relationships(story_id, resolved, **bound)
    history = await get_character_event_history(
        story_id, names=[resolved], per_person=5, verified_only=True, **bound,
    )
    key_events = [text for row in history for text in row["events"]]
    verified_chapters = {fact.chapter_id for fact in facts}
    pending = []
    for item in await get_foreshadowing_list(novel_id, include_planned=False, **bound):
        if item.get("status") != "pending" or item.get("source_chapter") not in verified_chapters:
            continue
        related = {alias_map.get(str(person).strip(), str(person).strip())
                   for person in item.get("related") or []}
        if resolved not in related:
            continue
        text = f"{item.get('name') or ''}：{item.get('content') or ''}".strip("：")
        if text and text not in pending:
            pending.append(text)
    result = {
        "name": resolved,
        "last_chapter": last_chapter,
        "last_appearance": last_appearance,
        "relationships": relationships[:10],
        "key_events": key_events[:5],
        "pending_foreshadowing": pending[:3],
    }
    if chapter_end is not None:
        rows = await _load_fact_corrections(novel_id)
        source = await _correction_source(story_id, chapter_end)
        projected = {"name": resolved, "summary": "", "properties": {"current_state": ""}}
        _apply_corrections_to_world({"characters": [projected]}, rows, source)
        entries = await get_chapter_observation_entries(story_id, chapter_end)
        result.update(author_settings=projected.get("author_settings", []),
                      author_current_state=projected["properties"]["current_state"] if projected.get("state_source") == "author" else "",
                      chapter_observations=entries.get(resolved, {}), chapter_end=chapter_end)
    return result


async def get_chapter_affect_hints(story_id: int, chapter_number: int, *, verified_only: bool = False) -> list[dict]:
    """Chapter affect is a recent observation, never a permanent identity rule."""
    fact = await get_chapter_memory_fact(story_id, chapter_number)
    from src.extraction.semantic_review import is_usable_projection
    if verified_only and fact is not None and not is_usable_projection(fact):
        fact = None
    if chapter_number <= 0:
        return []
    entries = await get_chapter_observation_entries(story_id, chapter_number, fact=fact, verified_only=verified_only)
    result = []
    present = set(fact.present_characters or []) | {c.name for c in fact.local_participants} if fact else set()
    for name, entry in entries.items():
        if name not in present and not entry.get("author_observation_corrected"):
            continue
        if entry["emotions"] or entry["attitudes"] or entry.get("author_observation_notes"):
            result.append({"name": name, "chapter": chapter_number, **entry})
    return result


async def get_chapter_observation_entries(story_id: int, chapter_number: int, *, fact=None,
                                          content: str | None = None, chapter_id: int | None = None,
                                          verified_only: bool = False) -> dict:
    from app.services.writing_context import chapter_character_observations
    from app.services.scoped_memory_corrections import ChapterCorrectionSource, apply_observation_corrections
    if chapter_number <= 0:
        return {}
    if content is not None and chapter_id is not None:
        from src.db.main_app_bridge import html_to_plain
        plain = html_to_plain(content)
        source = ChapterCorrectionSource(story_id, chapter_id, chapter_number, hashlib.sha256(plain.encode()).hexdigest(), plain, content)
    else:
        source = await _correction_source(story_id, chapter_number)
    if source is None:
        return {}
    if fact is None:
        fact = await get_chapter_memory_fact(story_id, chapter_number)
    from src.extraction.semantic_review import is_usable_projection
    if verified_only and fact is not None and not is_usable_projection(fact):
        fact = None
    entries = chapter_character_observations(source.html_content, fact)
    rows = await _load_fact_corrections(str(story_id))
    return apply_observation_corrections(entries, rows, source)


async def get_local_participant_hints(story_id: int, chapter_number: int, *, verified_only: bool = False) -> list[dict]:
    from src.extraction.local_participants import participation_quote, display_local_name, covered_groups
    fact = await get_chapter_memory_fact(story_id, chapter_number)
    from src.extraction.semantic_review import is_usable_projection
    if verified_only and fact is not None and not is_usable_projection(fact):
        return []
    if fact is None or chapter_number <= 0:
        return []
    from src.services.foreshadowing_service import _load_source_texts
    texts = await _load_source_texts(str(story_id), {chapter_number}) if fact.local_participants else {}
    body = texts.get(chapter_number, "")
    covered=covered_groups(fact,body)
    return [{"name": display_local_name(character.name), "chapter": chapter_number,
             "evidence": participation_quote(fact, character),
             "aliases": list(character.new_aliases)} for character in fact.local_participants
            if character.name not in covered and participation_quote(fact, character) and participation_quote(fact, character) in body]


async def get_character_conditions(
    story_id: int,
    names: list[str] | None = None,
    chapter_end: int | None = None,
    *, verified_only: bool = False,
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
    name_set = {n.strip() for n in names if n and n.strip()} if names is not None else None
    if name_set is not None and not name_set:
        return []
    try:
        facts = await _load_chapter_facts(str(story_id), chapter_end=chapter_end,
            **({'verified_only': True} if verified_only else {}))
    except Exception as exc:
        logger.warning("人物状态事实读取失败 story=%s: %s", story_id, exc)
        return []
    try:
        from app.services.scoped_memory_corrections import describe_correction
        correction_rows = await _load_fact_corrections(str(story_id))
        state_rows = [row for row in correction_rows
            if (correction := describe_correction(row)) is not None
            and correction["kind"] == "character" and correction["field"] == "state"]
        correction_sources = {}
        for row in state_rows:
            correction = describe_correction(row)
            if correction["scope"] != "chapter":
                continue
            source = await _correction_source(story_id, chapter_id=correction["chapter_id"])
            if source is not None:
                correction_sources[source.chapter_number] = source
    except Exception as exc:
        logger.warning("人物状态勘误读取失败 story=%s: %s", story_id, exc)
        return []
    runs: dict[str, tuple[int, str]] = {}
    for fact in facts:
        from src.extraction.semantic_review import is_usable_projection
        if verified_only and not is_usable_projection(fact):
            continue
        ch = getattr(fact, "chapter_id", None)
        if ch is None:
            continue
        observations = []
        for c in getattr(fact, "characters", None) or []:
            nm = (getattr(c, "name", "") or "").strip()
            text = (getattr(c, "appearance", "") or "").strip()
            if not nm or not text or (name_set is not None and nm not in name_set):
                continue
            if not _is_current_character_state(fact, c):
                continue
            observations.append({"name": nm, "summary": text})
        if state_rows:
            # Correct the source observation before deriving its persistence
            # run. Applying only to the final profile left this hard snapshot
            # contradicting the same author's version-bound correction.
            _apply_corrections_to_world({"characters": observations}, state_rows, correction_sources.get(ch))
        for observation in observations:
            nm, text = observation["name"], observation["summary"]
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
        and not (o.get("override_json") or {}).get("superseded_by")
        and (((o.get("override_json") or {}).get("corrected_text") or "").strip()
             or (o.get("override_json") or {}).get("operation") == "clear")
    ]


async def list_fact_corrections(story_id: int) -> list[dict]:
    """勘误列表（前端展示用）。"""
    rows = await _load_fact_corrections(str(story_id))
    out = []
    from app.services.scoped_memory_corrections import describe_correction
    for r in rows:
        correction = describe_correction(r)
        if correction is None:
            continue
        correction["status"] = "active"
        if correction["scope"] == "chapter":
            source = await _correction_source(story_id, chapter_id=correction["chapter_id"])
            correction["status"] = "active" if source and source.source_digest == correction["source_digest"] else "source_changed"
            if source:
                correction["chapter_number"] = source.chapter_number
        out.append(correction)
    return out


def _read_correction_source(story_id: int, chapter_number: int | None = None, chapter_id: int | None = None):
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from shared.models.chapter import Chapter
    from src.db.main_app_bridge import html_to_plain
    from app.services.scoped_memory_corrections import ChapterCorrectionSource

    if chapter_number is not None and chapter_number <= 0:
        return None
    query = select(Chapter.id, Chapter.chapter_number, Chapter.novel_content).where(Chapter.story_id == story_id)
    if chapter_id is not None:
        query = query.where(Chapter.id == chapter_id)
    elif chapter_number is not None:
        query = query.where(Chapter.chapter_number == chapter_number)
    else:
        query = query.order_by(Chapter.chapter_number.desc()).limit(1)
    with SessionLocal() as db:
        row = db.execute(query).first()
        if row is None:
            return None
        plain = html_to_plain(row.novel_content)
        return ChapterCorrectionSource(story_id, row.id, row.chapter_number,
            hashlib.sha256(plain.encode()).hexdigest(), plain, row.novel_content or "")


async def _correction_source(story_id: int, chapter_number: int | None = None, *, chapter_id: int | None = None):
    return await asyncio.to_thread(_read_correction_source, story_id, chapter_number, chapter_id)


async def save_fact_correction(story_id: int, kind: str, key: str, corrected_text: str, *,
                               scope: str | None = None, field: str = "state", chapter_id: int | None = None,
                               target: str = "", operation: str = "replace", author_note: str = "",
                               expected_source_digest: str | None = None, supersedes_id: int | None = None) -> dict:
    """保存一条勘误：character → char:{name}，foreshadowing → fs:{uuid}（同 key upsert）。"""
    if kind not in ("character", "foreshadowing"):
        raise ValueError(f"不支持的勘误类型：{kind}")
    from src.db import entity_override_store

    if not key.strip():
        raise ValueError("勘误对象不能为空")
    if not corrected_text.strip() and operation != "clear":
        raise ValueError("勘误内容不能为空")
    if scope is None and operation != "replace":
        raise ValueError("清除标签需要明确的本章范围")
    from app.services.scoped_memory_corrections import correction_key, describe_correction
    source = None
    payload = {"kind": kind, "corrected_text": corrected_text.strip()}
    extra = {}
    if scope is not None:
        if scope not in ("chapter", "story"):
            raise ValueError("请选择本章纠正或永久设定")
        if kind == "foreshadowing":
            field = "foreshadowing"
        if field in ("emotion", "attitude") and len(corrected_text.strip()) > 20:
            raise ValueError("情绪和态度标签最多20字")
        payload.update(scope=scope, entity_key=key.strip(), field=field, target=target.strip(),
                       operation=operation, author_note=author_note.strip())
        if scope == "chapter":
            if type(chapter_id) is not int or chapter_id <= 0:
                raise ValueError("本章纠正需要明确的章节")
            if expected_source_digest is None:
                raise ValueError("本章纠正需要当前正文版本，请刷新后再保存")
            source = await _correction_source(story_id, chapter_id=chapter_id)
            if source is None or not source.content.strip():
                raise ValueError("本章尚无正文，不能保存章内纠正")
            if expected_source_digest is not None and expected_source_digest != source.source_digest:
                raise ValueError("本章正文已改变，请重新打开勘误后再保存")
            payload.update(chapter_id=source.chapter_id, chapter_number=source.chapter_number,
                           source_digest=source.source_digest)
            extra["expected_source"] = (story_id, source.chapter_id, source.source_digest)
        if describe_correction({"override_json": payload}) is None:
            raise ValueError("本章可纠正现状、情绪和对象化态度；永久设定请使用人设字段")
    if supersedes_id is not None:
        if type(supersedes_id) is not int or supersedes_id <= 0:
            raise ValueError("原勘误标识无效")
        extra["supersedes_id"] = supersedes_id
    override_key = correction_key(kind, key.strip(), scope or "legacy", field,
                                  chapter_id=source.chapter_id if source else None, target=target.strip())
    correction_id = await entity_override_store.save_override(
        novel_id=str(story_id),
        override_type="fact_correction",
        override_key=override_key,
        override_json=payload,
        **extra,
    )
    _invalidate_story_memory_cache(story_id)
    return {"ok": True, "correction_id": correction_id} if scope is not None else {"ok": True}


async def delete_fact_correction(story_id: int, override_id: int) -> bool:
    """删除一条勘误（恢复自动抽取的事实）。"""
    from src.db import entity_override_store

    ok = await entity_override_store.delete_override(str(story_id), override_id)
    _invalidate_story_memory_cache(story_id)
    return ok


def _apply_corrections_to_world(world: dict, corrections: list[dict], source=None) -> dict:
    """把勘误覆盖应用到世界状态（纯函数：读取路径复用 + 单测直测）。

    character 勘误覆盖角色 summary；foreshadowing 勘误覆盖伏笔 summary。
    被覆盖的条目附加 corrected / correction_id 标记（前端展示修正态）。
    """
    from app.services.scoped_memory_corrections import apply_world_corrections
    return apply_world_corrections(world, corrections, source)


# ─── 世界状态 ────────────────────────────────────────


async def get_story_world_state(
    story_id: int,
    last_n: int | None = None,
    chapter_end: int | None = None,
    include_planned_foreshadowing: bool = True,
    *, verified_only: bool = False,
) -> dict:
    """聚合全书事实，返回写作侧消费的形状。

    characters: [{name, summary, attributes, properties}]
    foreshadowing: [{uuid, name, summary, attributes, properties, latest_status}]
    conflicts: [{fact}]
    recent_events: [{fact, evidence}]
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
        novel_id, last_n=last_n, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}),
    )
    ab_memory.log_event(
        story_id, "world_state_loaded", facts=len(facts),
        last_n=last_n, chapter_end=chapter_end,
    )

    people: dict[str, dict] = {}
    from src.extraction.semantic_review import is_usable_projection
    for fact in facts:
        if verified_only and fact.chapter_id > 0 and not fact.source_digest:
            continue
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
            if verified_only and fact.chapter_id > 0 and not is_usable_projection(fact):
                continue  # Keep source-bound names, never turn legacy state into a hard rule.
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
                    if _is_current_character_state(fact, c):
                        entry["latest"] = ap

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
            "current_state": e["latest"],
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
        if chapter_end is not None and first_ch and first_ch > chapter_end:
            continue
        # 注意用 `or` 而非 .get(k, default)：图谱侧 status 可能显式为 None，
        # 而 .get 的默认值只在「键不存在」时生效，会把 None 原样漏给下游。
        attrs = {"status": f.get("status") or "pending"}
        last_ch = f.get("last_chapter") or 0
        foreshadowing.append({
            "uuid": f.get("canonical_id") or f.get("name", ""),
            "name": f.get("name", ""),
            "summary": f"第{f.get('first_chapter')}章埋下：{f.get('content') or f.get('name')}",
            "attributes": attrs,
            "properties": attrs,
            "latest_status": f.get("status") or "pending",
            "canonical_id": f.get("canonical_id"),
            "source_chapter": f.get("source_chapter"),
            "status_source": f.get("status_source", "extraction"),
            "review_reasons": f.get("review_reasons", []),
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

    if verified_only:
        facts = [fact for fact in facts if fact.chapter_id <= 0 or is_usable_projection(fact)]
        known_source_chapters = {fact.chapter_id for fact in facts if fact.chapter_id > 0}
        foreshadowing = [item for item in foreshadowing
            if item.get("source_chapter") in known_source_chapters or item.get("status_source") == "author"]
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
            frame = _event_frame_prefix(ev.narrative_frame)
            summary = f"{frame}{ev.summary}" if frame else ev.summary
            recent_events.append({
                "fact": f"第{fact.chapter_id}章：{summary}"
                        + (f"（{ev.location}）" if ev.location else ""),
                "evidence": ev.evidence,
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
    if verified_only:
        from app.services.scoped_memory_corrections import describe_correction
        existing_names = {item["name"] for item in characters}
        for row in corrections:
            correction = describe_correction(row)
            if correction and correction["kind"] == "character" and correction["key"] not in existing_names:
                name = correction["key"]
                characters.append({"name": name, "summary": "", "properties": {"current_state": ""},
                                   "attributes": {"current_state": ""}})
                existing_names.add(name)
    correction_source = (await _correction_source(story_id, chapter_end)
        if any((r.get("override_json") or {}).get("scope") == "chapter" for r in corrections) else None)
    _apply_corrections_to_world(
        {"characters": characters, "foreshadowing": foreshadowing}, corrections, correction_source,
    )

    return {
        "characters": characters,
        "foreshadowing": foreshadowing,
        "conflicts": list(conflict_map.values())[:10],
        "recent_events": recent_events[:10],
        "concepts": concepts[:12],
        "locations": list(location_map.values())[:40],
    }


async def get_all_characters(story_id: int, *, chapter_end: int | None = None, verified_only: bool = False) -> list[dict]:
    """全部人物实体（含外观摘要），供「从作品记忆发现角色」使用。

    形状兼容旧图谱接口：{uuid, name, labels, summary, attributes}。
    """
    world = await get_story_world_state(story_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))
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


async def get_character_relationships(story_id: int, name: str, *, chapter_end: int | None = None) -> list[dict]:
    """某人物的全部关系 → [{target_name, relation_type, state, fact}]。"""
    novel_id = str(story_id)
    from src.services.alias_resolver import build_alias_map
    from src.services.entity_aggregator import aggregate_person
    bound = {"chapter_end": chapter_end} if chapter_end is not None else {}
    alias_map = await build_alias_map(novel_id, **bound)
    resolved = alias_map.get(name.strip(), name.strip())
    profile = await aggregate_person(novel_id, resolved, **bound)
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
    story_id: int, name: str, *, chapter_end: int | None = None, verified_only: bool = False,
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

    alias_map = await build_alias_map(novel_id, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))
    resolved = alias_map.get(name.strip(), name.strip())
    profile = await aggregate_person(novel_id, resolved, chapter_end=chapter_end,
        **({"verified_only": True} if verified_only else {}))
    d = profile.model_dump()

    props = {"personality": "", "motivation": "", "current_state": "", "role_type": ""}
    # 经历可包含回忆、梦境或转述，不能把最后一条经历当作当前处境。
    conditions = await get_character_conditions(story_id, [resolved], chapter_end,
        **({"verified_only": True} if verified_only else {}))
    if conditions:
        props["current_state"] = conditions[-1]["condition"]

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
    profile_result = {
        "name": resolved,
        "summary": summary,
        "properties": props,
        "attributes": props,
        "relationships": relationships,
    }
    corrections = await _load_fact_corrections(novel_id)
    correction_source = (await _correction_source(story_id, chapter_end)
        if any((r.get("override_json") or {}).get("scope") == "chapter" for r in corrections) else None)
    _apply_corrections_to_world({"characters": [profile_result]}, corrections, correction_source)
    return profile_result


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
    """列表和历史流转共用同一身份/证据校验，不另外按相似度收账。"""
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from src.services.foreshadowing_service import get_foreshadowing_events
    return await get_foreshadowing_events(str(story_id))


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


async def search_graph(
    story_id: int, query: str, num_results: int = 20, *, chapter_end: int | None = None,
) -> dict:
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

    # CB-02：对话检索与写作锚点同一信任边界——未过审的事实不许以「基于事实」
    # 名义注入（作者勘误层在下方统一覆盖）。
    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end, verified_only=True)
    correction_rows = await _load_fact_corrections(novel_id)
    from app.services.scoped_memory_corrections import apply_world_corrections, describe_correction

    chapter_state_ids = {c["chapter_id"] for row in correction_rows
        if (c := describe_correction(row)) and c["scope"] == "chapter" and c["field"] == "state"}
    correction_sources = {}
    for chapter_id in chapter_state_ids:
        source = await _correction_source(story_id, chapter_id=chapter_id)
        if source and (chapter_end is None or source.chapter_number <= chapter_end):
            correction_sources[source.chapter_number] = source

    def score(text: str) -> int:
        return sum(1 for t in terms if t in text)

    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    episodes: set[str] = set()

    for fact in facts:
        ch = fact.chapter_id
        character_view = {"characters": [{"name": c.name, "summary": c.appearance or ""}
            for c in fact.characters if _is_current_character_state(fact, c)]}
        # Correct each source observation before selecting its latest state.
        # A correction to an old chapter must not replace a later new state.
        apply_world_corrections(character_view, correction_rows, correction_sources.get(ch))
        chapter_states = {c["name"]: c["summary"] for c in character_view["characters"]}
        for c in fact.characters:
            name = (c.name or "").strip()
            if not name:
                continue
            previous = nodes.get(name, {})
            summary = chapter_states.get(name) or previous.get("summary", "")
            if ch <= 0 and c.appearance:
                summary = "作者设定：" + c.appearance
            abilities = previous.get("_abilities", [])
            abilities = list(dict.fromkeys([*abilities, *(a.name for a in c.abilities_gained)]))
            nodes[name] = {"name": name, "summary": summary, "labels": ["Character"], "_score": 0,
                           "_abilities": abilities}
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
                frame = _event_frame_prefix(ev.narrative_frame)
                edges.append({"fact": f"第{ch}章：{frame}{ev.summary}", "_score": score(text)})
                episodes.add(f"第{ch}章")
        for fs in fact.foreshadowing:
            text = f"{fs.name} {fs.content}"
            nodes[fs.name] = {
                    "name": fs.name,
                    "summary": fs.content or "",
                    "labels": ["Foreshadowing"],
                    "canonical_id": fs.canonical_id,
                    "_score": score(text),
            }
            if score(text):
                episodes.add(f"第{ch}章")
        for loc in fact.locations:
            text = f"{loc.name} {loc.description or ''}"
            if score(text):
                nodes[loc.name] = {"name": loc.name, "summary": loc.description or "", "labels": ["Location"], "_score": score(text)}

    # 作者勘误优先于抽取（与 get_story_world_state 共用同一覆盖层，不另起信任逻辑）。
    if correction_rows:
        # Explicit permanent author settings need no automatic extraction
        # candidate, and should be searchable by their corrected content.
        for row in correction_rows:
            correction = describe_correction(row)
            if correction and correction["kind"] == "character" and correction["scope"] in ("story", "legacy"):
                name = correction["key"]
                nodes.setdefault(name, {"name": name, "summary": "", "labels": ["Character"], "_score": 0})
        char_items = [n for n in nodes.values() if "Character" in (n.get("labels") or [])]
        fs_items = [n for n in nodes.values() if "Foreshadowing" in (n.get("labels") or [])]
        world_view = {
            "characters": [{"name": n["name"], "summary": n["summary"] or ""} for n in char_items],
            "foreshadowing": [
                {"uuid": n.get("canonical_id") or n["name"], "name": n["name"], "summary": n["summary"] or ""}
                for n in fs_items
            ],
        }
        apply_world_corrections(world_view, correction_rows)
        for node, item in zip(char_items, world_view["characters"]):
            node["summary"] = item["summary"]
            if item.get("author_settings"):
                node["summary"] += "；作者设定：" + "；".join(item["author_settings"])
        for node, item in zip(fs_items, world_view["foreshadowing"]):
            node["summary"] = item["summary"]

    for node in nodes.values():
        if node.get("_abilities"):
            node["summary"] += "；能力：" + "、".join(node["_abilities"][:5])
        node["_score"] = score(f"{node['name']} {node['summary']}")
    sorted_nodes = sorted((n for n in nodes.values() if n["_score"]), key=lambda n: -n["_score"])[:num_results]
    for n in sorted_nodes:
        n.pop("_score", None)
        n.pop("canonical_id", None)
        n.pop("_abilities", None)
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
    from app.services.chapter_status import chapter_statuses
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
                    Chapter.id, Chapter.content_version, Chapter.chapter_number,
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
            states = chapter_statuses(db, rows)
        for row in rows:
            if states[row.chapter_number] != "written":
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
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

    # Counts cannot detect re-extraction of an existing chapter. Fingerprint
    # the current, source-validated payload; a same-body correction must refresh
    # consumers too. The heavy diagnostic column is excluded by this reader.
    facts = await _load_chapter_facts(novel_id)
    revision = hashlib.sha256(json.dumps(
        [fact.model_dump(mode="json") for fact in facts],
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()

    return {
        "built": bool(synced),
        "character_count": chars,
        "foreshadowing_count": len(fs),
        "total_entities": len(entities),
        "edge_count": 0,  # 关系走人物档案，不再单独计边
        "synced_chapter_numbers": synced,
        "memory_revision": revision,
        # paused 不算“分析中”：那是被搁置/崩溃恢复的死任务，不代表正在跑
        "analyzing": bool(active_task and active_task.get("status") == "running"),
        "task_status": (active_task or {}).get("status"),
        "last_status": latest_status,
    }


async def _get_running_task(novel_id: str) -> dict | None:
    from src.db import analysis_task_store

    return await analysis_task_store.get_running_task(novel_id, include_timing=True)


async def start_fact_extraction(
    story_id: int,
    chapter_start: int | None = None,
    chapter_end: int | None = None,
    force: bool = False,
    *,
    target_chapters: list[int] | None = None,
    deep_review: bool | None = None,
) -> tuple[str | None, str]:
    """启动事实抽取分析任务，返回 (task_id, error)。task_id 为 None 表示失败。

    ``target_chapters`` 用于补抽缺口：force 只重置这些章，不把中间已完成章打回 pending。
    ``deep_review`` 为 None 时按章号走分层策略；显式 False 表示这一章只跑主抽取
    （写后逐章补抽走这条路，否则每章都以 force=True 起任务，永远拿不到分层的好处）。
    """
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
    await chapter_store.ensure_chapters_registered(novel_id, target_chapters)
    start = chapter_start or 1
    end = chapter_end or max(c["chapter_num"] for c in chapters)
    if start > end:
        return None, "无效的章节范围"

    service = get_analysis_service()
    try:
        task_id = await service.start(
            novel_id, start, end, force=force, target_chapters=target_chapters,
            deep_review=deep_review,
        )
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
    """当前进行中的分析任务 → {task_id, status, current_chapter, chapter_start, chapter_end, stage}。"""
    task = await _get_running_task(str(story_id))
    if not task:
        return None
    timing = task.get("timing_summary") or {}
    return {
        "task_id": task["id"],
        "status": task["status"],
        "current_chapter": task.get("current_chapter") or 0,
        "chapter_start": task.get("chapter_start") or 0,
        "chapter_end": task.get("chapter_end") or 0,
        "stage": timing.get("stage") if isinstance(timing, dict) else None,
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
    """与 ChapterFact.source_digest 使用同一份纯文本 SHA-256。

    HTML 样式变化不影响纯文本；段落/空白变化会改变原文证据版本，必须同步。
    不能用去空白的 SHA-1 判为未变、同时用逐字 SHA-256 拒绝读取旧事实。
    """
    from src.db.main_app_bridge import html_to_plain

    text = html_to_plain(novel_content or "")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
    expected_content: str | None = None,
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
                .with_for_update()
                .first()
            )
            if row is None:
                return
            if expected_content is not None and _chapter_facts_hash(row.novel_content) != _chapter_facts_hash(expected_content):
                return
            row.facts_content_hash = content_hash
            row.facts_task_id = task_id
            db.commit()
    except Exception as exc:  # noqa: BLE001 记账失败只影响去重，不影响主流程
        logger.debug("事实同步记账失败 story=%s ch=%s: %s", story_id, chapter_number, exc)


async def _extraction_covers_chapter(
    story_id: int, task_id: str, chapter_number: int, expected_digest: str | None = None,
) -> bool:
    """复用该任务已完成且仍匹配当前原文的叶，不改变整体任务状态。"""
    try:
        task = await get_extraction_task(task_id)
    except Exception as exc:  # noqa: BLE001 查不到就不认账，宁可重抽
        logger.debug("任务状态查询失败 task=%s: %s", task_id, exc)
        return False
    if not task:
        return False
    if str(task.get("status") or "") not in (
        "running", "processing", "paused", "completed", "completed_with_errors",
    ):
        return False
    start = int(task.get("chapter_start") or 0)
    end = int(task.get("chapter_end") or 0)
    if not (start <= chapter_number <= end):
        return False
    # 整体任务仍运行/暂停时也可复用已经完成的本章；实际叶失败、截断或
    # 版本过期仍不能复用。不清掉已付费事实，也不推进作者暂停的整体任务。
    try:
        from src.db import chapter_store

        chapter = await chapter_store.get_chapter_content(str(story_id), chapter_number)
    except Exception as exc:  # noqa: BLE001
        logger.debug("章节分析状态查询失败 ch=%s: %s", chapter_number, exc)
        return False
    if str((chapter or {}).get("analysis_status") or "") not in ("completed", "done"):
        return False
    try:
        fact = await get_chapter_memory_fact(story_id, chapter_number)
        if expected_digest is None:
            content, _, _ = _read_chapter_sync_state(story_id, chapter_number)
            if content is None:
                return False
            expected_digest = _chapter_facts_hash(content)
        # 任务状态不等于事实仍存在。集中读取已拒绝截断、排除和旧正文版本。
        return fact is not None and bool(fact.source_digest) and fact.source_digest == expected_digest
    except Exception as exc:
        logger.debug("任务覆盖的当前事实检查失败 ch=%s: %s", chapter_number, exc)
        return False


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


async def forget_chapter_memory(story_id: int, chapter_number: int) -> int:
    """章节被删除/编号变化后，彻底清掉该编号的旧事实与向量。

    `sync_chapter_facts` 在章节不存在时直接返回（没有正文可对齐），不会清理
    残留事实；删除章节必须显式走这里，否则删掉第 5 章后记忆仍会把它召回。
    """
    try:
        from src.db import chapter_store

        deleted = await _clear_chapter_memory(story_id, chapter_number)
        # 主应用章节已删，analyzer 镜像行不能留：否则分析页/图谱仍把它当待分析章。
        await chapter_store.delete_analyzer_chapter(str(story_id), chapter_number)
        if deleted:
            logger.info("章节已删除，旧记忆清理 story=%s ch=%s facts=%s", story_id, chapter_number, deleted)
        return deleted
    except Exception as exc:  # noqa: BLE001 清理失败不阻塞章节删除
        logger.warning("章节删除后记忆清理失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
        return 0


async def _clear_chapter_memory(story_id: int, chapter_number: int, *, expected_content: str | None = None) -> int:
    """Remove superseded facts and vectors before another extraction can use them."""
    from src.db import chapter_store
    from src.services import embedding_service

    from src.db.main_app_bridge import html_to_plain
    deleted = await chapter_store.delete_chapter_facts(str(story_id), [chapter_number],
        **({"expected_content": html_to_plain(expected_content)} if expected_content is not None else {}))
    await embedding_service.delete_chapter_vectors(str(story_id), chapter_number,
        **({"expected_source_digest": _chapter_facts_hash(expected_content)} if expected_content is not None else {}))
    _invalidate_story_memory_cache(story_id)
    return deleted


def is_short_story(story_id: int, *, db=None) -> bool:
    """作品是否标记为短篇（``length_type == 'short'``）。"""
    try:
        from shared.models.story import Story

        if db is not None:
            row = db.get(Story, story_id)
            return bool(row and (row.length_type or "long") == "short")
        from app.core.database import SessionLocal

        with SessionLocal() as local_db:
            row = local_db.get(Story, story_id)
            return bool(row and (row.length_type or "long") == "short")
    except Exception as exc:  # noqa: BLE001 读不到就按长篇处理，保持旧行为
        logger.debug("读取作品篇幅失败 story=%s: %s", story_id, exc)
        return False


def should_skip_auto_fact_extraction(story_id: int, *, db=None) -> bool:
    """单章极短篇才跳过自动记忆抽取；多章短篇（≥2 章）同样走轻量抽取保持前后连贯。

    此前只要是 short 就全量跳过，导致 6~12 章多章短篇连写时全无记忆事实、道具/地点反复吃书。
    """
    short = is_short_story(story_id) if db is None else is_short_story(story_id, db=db)
    if not short:
        return False
    try:
        from sqlalchemy import func, select as _select
        from app.services.outline_service import parse_outline
        from app.services.conversation_tools.textutils import _leaf_texts
        from shared.models.chapter import Chapter
        from shared.models.story import Story

        def _check(session) -> bool:
            row = session.get(Story, story_id)
            if not row:
                return False
            planned = len(_leaf_texts(parse_outline(row.plots)))
            written = int(
                session.scalar(
                    _select(func.count(Chapter.id)).where(
                        Chapter.story_id == story_id,
                        Chapter.chapter_number > 0,
                    )
                )
                or 0
            )
            return max(planned, written) <= 1

        if db is not None:
            return _check(db)
        from app.core.database import SessionLocal

        with SessionLocal() as local_db:
            return _check(local_db)
    except Exception as exc:  # noqa: BLE001
        logger.debug("判断是否跳过短篇抽取失败 story=%s: %s", story_id, exc)
        return False


def auto_fact_sync_enabled(story_id: int, *, auto_sync: bool = True, db=None) -> bool:
    """单一真值：该作品本次写入是否实际会排入自动事实抽取。"""
    return bool(auto_sync) and not should_skip_auto_fact_extraction(story_id, db=db)


def sync_receipt_message(story_id: int, *, auto_sync: bool = True, panel: bool = True) -> str:
    """统一写后记忆同步回执文案，与实际是否调度完全一致。"""
    from app.services import memory_facts as _mf  # pragma: no cover

    if not auto_sync:
        return "本轮未启用自动记忆同步。" if panel else "本轮未启用自动事实同步。"
    if _mf.should_skip_auto_fact_extraction(story_id):
        return (
            "单章短篇默认未开启自动记忆同步，需要时可在右侧「作品记忆」手动同步。"
            if panel else "单章短篇默认未开启自动事实同步。"
        )
    if panel:
        return "记忆同步已排入后台，稍后可在右侧「作品记忆」查看。"
    return "事实同步已排入后台，尚未确认完成；请以章节记忆同步状态为准。"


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

    from app.services.chapter_status import chapter_statuses

    from app.services.chapter_status import content_status

    state = content_status(content)
    if state == "draft":
        from app.core.database import SessionLocal
        from shared.models.chapter import Chapter

        with SessionLocal() as db:
            row = db.query(Chapter).filter_by(story_id=story_id, chapter_number=chapter_number).first()
            if not row or row.novel_content != content or chapter_statuses(db, [row])[chapter_number] != "written":
                return "skip_draft", "疑似草稿，保留原文并暂停自动提取"
    if state == "empty":
        # 清空正文不能只跳过抽取：旧 ChapterFact 和章节向量仍会被写作记忆召回。
        # 同时清除抽取指纹，否则重写回旧正文时会误以为那次任务仍覆盖本章。
        try:
            deleted = await _clear_chapter_memory(story_id, chapter_number, expected_content=content)
            _write_chapter_sync_state(story_id, chapter_number, content_hash=None, task_id=None, expected_content=content)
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
    if recorded_task and recorded_hash != content_hash:
        # 旧 SHA-1 账本或编辑后恢复到相同正文：源指纹已逐字匹配的完成事实
        # 可直接迁移账本，避免配置升级/无内容变化导致全书重新付费。
        try:
            fact = await get_chapter_memory_fact(story_id, chapter_number)
            if fact and fact.source_digest == content_hash:
                covered = await _extraction_covers_chapter(story_id, recorded_task, chapter_number, content_hash)
                if covered:
                    _write_chapter_sync_state(
                        story_id, chapter_number, content_hash=content_hash, task_id=recorded_task,
                        expected_content=content,
                    )
                    return "skip_unchanged", f"原文事实仍匹配，已更新 task={recorded_task} 的指纹账本"
        except Exception as exc:
            logger.debug("旧事实指纹迁移检查失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
    if recorded_hash == content_hash and recorded_task:
        covered = await _extraction_covers_chapter(story_id, recorded_task, chapter_number, content_hash)
        if covered:
            logger.info(
                "事实同步跳过（正文未变，已由 task=%s 抽取）story=%s ch=%s",
                recorded_task, story_id, chapter_number,
            )
            return "skip_unchanged", f"正文未变，已由 task={recorded_task} 抽取"

    try:
        retained_fact = await get_chapter_memory_fact(story_id, chapter_number)
        retains_current_source = bool(retained_fact and retained_fact.source_digest == content_hash)
    except Exception as exc:
        logger.warning("同步前旧事实版本查询失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
        return "failed", str(exc)

    if retains_current_source and getattr(retained_fact, "source_review_complete", False):
        # 正文没变、事实已完整：不要再起 force 任务。force 会把章节改回 pending，
        # 记忆链瞬间变 0/1，并让作者为同一章重复付一次数分钟抽取。
        _write_chapter_sync_state(
            story_id, chapter_number, content_hash=content_hash, task_id=recorded_task,
            expected_content=content,
        )
        logger.info("事实同步跳过（已有同源完整事实）story=%s ch=%s", story_id, chapter_number)
        return "skip_unchanged", "当前正文已有完整事实，跳过重复抽取"

    if recorded_hash is not None and (
        recorded_hash != content_hash or (recorded_task and not covered)
    ) and not retains_current_source:
        try:
            deleted = await _clear_chapter_memory(story_id, chapter_number, expected_content=content)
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
        from src.db import chapter_store

        same_assignment = recorded_hash == content_hash and recorded_task == active.get("task_id")
        active_leaf = (await chapter_store.get_chapter_content(str(story_id), chapter_number)
                       if same_assignment or retains_current_source else None)
        if active_leaf and ((same_assignment and active_leaf.get("analysis_status") in ("pending", "processing"))
                or (retains_current_source and active_leaf.get("error_type") == "semantic_review")):
            # This exact source is already assigned to the live task. Clearing
            # its ledger/status on a repeated save loses the completed result
            # and makes the waiter pay for a second extraction.
            from app.core.background import spawn

            spawn(_deferred_sync_chapter_facts(story_id, chapter_number),
                name=f"deferred-extract-{chapter_number}")
            return "deferred", "已有任务在跑，保留同版结果与复核状态，完成后继续核对"
        try:
            from src.db import analysis_task_store

            await analysis_task_store.update_chapter_analysis_status(
                str(story_id), chapter_number, "pending"
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("标记 pending 失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
        # 记账但不记 task：这一版正文还没人抽，等待者补抽时不会误判为已抽过
        _write_chapter_sync_state(
            story_id, chapter_number, content_hash=content_hash, task_id=None,
            expected_content=content,
        )
        from app.core.background import spawn

        spawn(
            _deferred_sync_chapter_facts(story_id, chapter_number),
            name=f"deferred-extract-{chapter_number}",
        )
        return "deferred", f"已有任务在跑（{active.get('task_id')}），已挂等待者"

    if recorded_hash == content_hash and recorded_task is None and not retains_current_source:
        # 编辑期间旧任务可能在首次清理后才写完向量；等它结束再清一次，
        # 然后才允许新版任务开始，避免旧实体被语义检索召回。
        try:
            await _clear_chapter_memory(story_id, chapter_number, expected_content=content)
        except Exception as exc:
            logger.warning("延迟补抽前清理失败 story=%s ch=%s: %s", story_id, chapter_number, exc)
            return "failed", str(exc)

    try:
        task_id, err = await start_fact_extraction(
            story_id, chapter_start=chapter_number, chapter_end=chapter_number, force=True,
            deep_review=False,
        )
    except Exception as exc:  # noqa: BLE001 抽取失败不阻塞主流程
        logger.warning("章节 %s 事实抽取失败 story=%s: %s", chapter_number, story_id, exc)
        return "failed", str(exc)

    if not task_id:
        logger.info("章节 %s 事实抽取未起任务 story=%s: %s", chapter_number, story_id, err)
        return "failed", err or "未起任务"

    _write_chapter_sync_state(
        story_id, chapter_number, content_hash=content_hash, task_id=task_id,
        expected_content=content,
    )
    return "started", f"task={task_id}"


async def ensure_chapter_facts_ready(
    story_id: int,
    chapter_number: int,
    *,
    timeout_seconds: int = 180,
    poll_seconds: float = 5.0,
) -> tuple[bool, str]:
    """批量写作检查点：等当前章事实同步完成后再写下一章。

    短篇仍沿用轻量模式，不强制抽取。长篇/短剧超时只阻止继续推进，不回滚已落正文。
    """
    if should_skip_auto_fact_extraction(story_id):
        return True, "short-story-skip"

    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(1, timeout_seconds)
    last_detail = "等待事实同步"
    while loop.time() < deadline:
        action, detail = await sync_chapter_facts(
            story_id, chapter_number, allow_defer=False,
        )
        last_detail = f"{action}:{detail}"
        if action in ("skip_unchanged", "skip_blank"):
            return True, detail
        if action in ("skip_missing", "skip_draft", "failed"):
            return False, detail
        await asyncio.sleep(max(0.5, poll_seconds))
    return False, f"事实同步超时：{last_detail}"


async def sync_chapter_range_facts(
    story_id: int,
    chapter_start: int,
    chapter_end: int,
    *,
    timeout_seconds: int = 600,
    poll_seconds: float = 5.0,
) -> tuple[bool, str]:
    """按检查点抽取一段尚未同步的章节，减少逐章启动任务的开销。"""
    if should_skip_auto_fact_extraction(story_id):
        return True, "short-story-skip"
    if chapter_start > chapter_end:
        return True, "empty-range"

    active = await get_active_extraction(story_id)
    if active:
        return False, f"已有分析任务在运行（{active.get('task_id')}）"

    from shared.models.chapter import FACTS_SYNC_PENDING_HASH, Chapter
    from app.core.database import SessionLocal
    from sqlalchemy import select
    from app.services.chapter_status import chapter_statuses

    with SessionLocal() as db:
        rows = db.execute(
            select(Chapter)
            .where(
                Chapter.story_id == story_id,
                Chapter.chapter_number >= chapter_start,
                Chapter.chapter_number <= chapter_end,
            )
            .order_by(Chapter.chapter_number)
        ).scalars().all()
        states = chapter_statuses(db, rows)
        pending = [
            row for row in rows
            if states[row.chapter_number] == "written"
            and (
                row.facts_task_id is None
                or row.facts_content_hash == FACTS_SYNC_PENDING_HASH
            )
        ]
        targets = [row.chapter_number for row in pending]
        contents = {row.chapter_number: row.novel_content or "" for row in pending}
    if not targets:
        return True, "already-synced"

    task_id, error = await start_fact_extraction(
        story_id,
        chapter_start=min(targets),
        chapter_end=max(targets),
        force=True,
        target_chapters=targets,
        deep_review=False,
    )
    if not task_id:
        return False, error or "未启动事实抽取任务"

    for chapter_number in targets:
        _write_chapter_sync_state(
            story_id,
            chapter_number,
            content_hash=_chapter_facts_hash(contents[chapter_number]),
            task_id=task_id,
            expected_content=contents[chapter_number],
        )

    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(1, timeout_seconds)
    last_status = "pending"
    while loop.time() < deadline:
        task = await get_extraction_task(task_id)
        last_status = str((task or {}).get("status") or "pending")
        if last_status == "completed":
            return True, f"task={task_id} {last_status}"
        if last_status == "completed_with_errors":
            uncovered: list[int] = []
            for chapter_number in targets:
                covered = await _extraction_covers_chapter(
                    story_id,
                    task_id,
                    chapter_number,
                    _chapter_facts_hash(contents[chapter_number]),
                )
                if not covered:
                    uncovered.append(chapter_number)
                    _write_chapter_sync_state(
                        story_id,
                        chapter_number,
                        content_hash=FACTS_SYNC_PENDING_HASH,
                        task_id=None,
                        expected_content=contents[chapter_number],
                    )
            if not uncovered:
                return True, f"task={task_id} completed_with_errors（各章覆盖已核对）"
            return False, (
                f"task={task_id} 完成但有未覆盖章节："
                + "、".join(str(number) for number in uncovered)
            )
        if last_status in ("failed", "cancelled"):
            for chapter_number in targets:
                _write_chapter_sync_state(
                    story_id,
                    chapter_number,
                    content_hash=FACTS_SYNC_PENDING_HASH,
                    task_id=None,
                    expected_content=contents[chapter_number],
                )
            return False, f"task={task_id} {last_status}"
        await asyncio.sleep(max(0.5, poll_seconds))
    for chapter_number in targets:
        _write_chapter_sync_state(
            story_id,
            chapter_number,
            content_hash=FACTS_SYNC_PENDING_HASH,
            task_id=None,
            expected_content=contents[chapter_number],
        )
    return False, f"task={task_id} 超时（{last_status}）"


async def recover_interrupted_fact_syncs() -> int:
    """Resume only tracked chapters left unsynced by an interrupted process."""
    from sqlalchemy import String, and_, cast, or_

    from app.core.database import SessionLocal
    from app.services.chapter_status import chapter_statuses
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
                Chapter.id, Chapter.content_version, Chapter.story_id,
                Chapter.chapter_number,
                Chapter.novel_content,
                Chapter.facts_content_hash,
                Chapter.facts_task_id,
                AnalyzerAnalysisTask.status,
                AnalyzerAnalysisTask.chapter_start,
                AnalyzerAnalysisTask.chapter_end,
                AnalyzerChapter.analysis_status,
                AnalyzerChapter.error_type,
                AnalyzerChapterFact.id.label("fact_id"),
                AnalyzerChapterFact.is_truncated,
                AnalyzerChapterFact.fact_json,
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

    from app.services.chapter_status import content_status

    pending: list[tuple[int, int]] = []
    for row in rows:
        state = content_status(row.novel_content)
        if state == "draft":
            with SessionLocal() as db:
                if chapter_statuses(db, [row])[row.chapter_number] == "draft":
                    continue
        blank = state == "empty"
        changed = (
            row.facts_content_hash is not None
            and row.facts_content_hash != _chapter_facts_hash(row.novel_content)
        )
        if row.status == "paused":
            # 用户主动暂停与崩溃恢复后的暂停不能混为一谈。保留任务供继续，
            # 但正文已变/已清空时先移走旧记忆，防止写作侧召回过期事实。
            if blank or changed:
                try:
                    await _clear_chapter_memory(row.story_id, row.chapter_number, expected_content=row.novel_content)
                    if blank:
                        _write_chapter_sync_state(
                            row.story_id, row.chapter_number,
                            content_hash=None, task_id=None,
                            expected_content=row.novel_content,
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
                            expected_content=row.novel_content,
                        )
                except Exception as exc:
                    logger.warning(
                        "暂停任务的旧事实清理失败 story=%s ch=%s: %s",
                        row.story_id, row.chapter_number, exc,
                    )
            continue
        if (not blank and not changed and row.analysis_status == "failed"
                and row.error_type == "semantic_review"
                and row.status in ("failed", "completed", "completed_with_errors")):
            # A terminal review failure is not an interrupted save. Keep its
            # paid candidate for an explicit review/upgrade retry; restarting
            # the app must not repeatedly pay for the same failed protocol.
            continue
        task_covers = (
            row.facts_task_id
            and row.status in ("completed", "completed_with_errors")
            and row.chapter_start <= row.chapter_number <= row.chapter_end
            and row.analysis_status in ("completed", "done")
            and row.fact_id is not None
            and not row.is_truncated
            and isinstance(row.fact_json, dict)
            and row.fact_json.get("source_digest") == _chapter_facts_hash(row.novel_content)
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
