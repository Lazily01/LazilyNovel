"""开写状态卡服务：作者打开章节时，聚合「写之前 30 秒该知道的全部」。

一次接口调用返回四个维度的数据，供右侧栏「开写状态卡」展示：
1. recent_chapters  — 最近章节元信息（标题/字数），摘要按需生成后从库中读取
2. current_characters — 本章事实明确确认在现实时线出场的角色
3. pending_foreshadowing — 待回收伏笔，标注已隔章节数（"隔了41章"）

摘要策略：**不做规则截取**（开头+结尾拼贴不是摘要，对作者无价值）。
改为用户点「生成摘要」后由 LLM 生成并存入 AnalysisResult 表（analysis_type=chapter_summary），
接口只读取已生成的摘要，未生成则返回空，由前端引导用户按需触发。
"""
from __future__ import annotations

import re
import json
from typing import Any

from app.core.logging import get_logger

logger = get_logger("services.writing_context")

_MAX_CHAPTERS = 3


def html_to_plain(html: str | None) -> str:
    """HTML 转纯文本：块级标签换行，剥掉其余标签。"""
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from src.db.main_app_bridge import html_to_plain as canonical_plain
    return canonical_plain(html)


def collect_recent_chapters(
    current_chapter_number: int,
    chapters: list[Any],
) -> list[dict]:
    """取当前章节之前的最近 N 章元信息。chapters 按 chapter_number 升序。

    只返回标题与字数；摘要由 LLM 按需生成后从 AnalysisResult 表读取。
    """
    prev = [c for c in chapters if (c.chapter_number or 0) < current_chapter_number]
    recent = prev[-_MAX_CHAPTERS:]
    return [
        {
            "chapter_number": c.chapter_number,
            "title": c.title or f"第{c.chapter_number}章",
            "word_count": len(html_to_plain(c.novel_content)),
        }
        for c in recent
    ]


def pick_current_characters(
    all_characters: list[dict],
    present_names: set[str] | None,
    limit: int | None = None,
) -> list[dict]:
    """只展示明确分类的在场角色；旧事实未知时不猜测。"""
    if present_names is None:
        return []
    present: list[dict] = []
    for node in all_characters:
        name = node.get("name", "")
        if name in present_names:
            present.append(node)
        if limit is not None and len(present) >= limit:
            break
    return present


def character_role_tags(profiles: str, bible: dict) -> dict[str, str]:
    """身份仅来自已保存的结构化设定，不从名字或出场次数猜测。"""
    tags: dict[str, str] = {}
    for character in bible.get("supporting_cast") or []:
        if isinstance(character, dict) and character.get("name"):
            tags[str(character["name"]).strip()] = "配角"
    hero = bible.get("protagonist")
    if isinstance(hero, dict) and hero.get("name"):
        tags[str(hero["name"]).strip()] = "主角"
    try:
        document = json.loads(profiles or "")
    except (ValueError, TypeError):
        return tags
    characters = document.get("characters", []) if isinstance(document, dict) else document
    if not isinstance(characters, list):
        return tags
    for character in characters:
        if not isinstance(character, dict) or not isinstance(character.get("name"), str):
            continue
        name = character["name"].strip()
        tag = character.get("tag")
        role = character.get("roleType")
        if name and role == "main":
            tags[name] = "主角"
        elif name and role in ("main", "secondary"):
            tags[name] = "配角"
    return tags


def character_profile_tags(profiles: str) -> dict[str, list[str]]:
    """Saved author tags remain separate from identity and chapter affect."""
    try:
        document = json.loads(profiles or "")
    except (ValueError, TypeError):
        return {}
    characters = document.get("characters", []) if isinstance(document, dict) else document
    if not isinstance(characters, list):
        return {}
    result = {}
    for character in characters:
        if not isinstance(character, dict) or not isinstance(character.get("name"), str):
            continue
        values = []
        for key in ("tag", "personality", "traits"):
            value = character.get(key)
            if isinstance(value, str) and value.strip():
                values.append(value.strip()[:80])
            elif isinstance(value, list):
                values.extend(item.strip()[:80] for item in value if isinstance(item, str) and item.strip())
        result[character["name"].strip()] = list(dict.fromkeys(values))[:4]
    return result


def chapter_character_observations(content: str | None, fact: Any) -> dict[str, dict]:
    """Only this source version supplies this chapter's affect observations."""
    from hashlib import sha256
    plain = html_to_plain(content)
    if fact is None or fact.source_digest != sha256(plain.encode()).hexdigest():
        return {}
    result = {}
    for character in [*fact.characters, *fact.local_participants]:
        entry = {"emotions": [], "attitudes": [],
                 "observations_review_needed": character.affect_review_needed,
                 "observations_known": character.emotions is not None and character.attitudes is not None
                                       and not character.affect_review_needed}
        for field in ("emotions", "attitudes"):
            observations = [observation for observation in getattr(character, field) or []
                            if observation.narrative_frame == "current" and observation.evidence.strip()
                            and observation.evidence.strip() in plain]
            # Read-only legacy projection: do not mutate a cached fact while
            # resolving positions or mark a repeated first occurrence as last.
            observations = [observation.model_copy() for observation in observations]
            from src.extraction.affect import order_observations
            if not order_observations(plain, observations):
                entry["observations_known"] = False
                entry["observations_review_needed"] = True
            entry[field] = [observation.model_dump() for observation in observations]
        result[character.name] = entry
    return result


def chapter_local_characters(content: str | None, fact: Any) -> list[dict]:
    """Project unnamed participants only within this exact chapter source."""
    from hashlib import sha256
    from src.extraction.local_participants import participation_quote, display_local_name
    plain = html_to_plain(content)
    if fact is None or fact.source_digest != sha256(plain.encode()).hexdigest():
        return []
    observations = chapter_character_observations(content, fact)
    result = []
    from src.extraction.local_participants import covered_groups
    covered = covered_groups(fact, plain)
    for character in fact.local_participants:
        if character.name in covered:
            continue  # Only the roster view; original group actions stay intact.
        quote = participation_quote(fact, character)
        if not quote or quote not in plain:
            continue
        summary = character.appearance if character.appearance_frame == "current" and bool(character.appearance_evidence.strip()) and character.appearance_evidence.strip() in plain else ""
        result.append({"name": character.name, "summary": "", "display_summary": summary or quote,
                       "display_name": display_local_name(character.name),
                       "role_tag": "未实名", "is_local_unresolved": True, "local_evidence": quote,
                       "local_aliases": [alias for alias in character.new_aliases if alias.strip() and alias.strip() in plain],
                       **observations.get(character.name, {})})
    return result


def chapter_scene_settings(content: str | None, fact: Any) -> list[dict]:
    """Keep scene time/place/environment paired with their individual quotes."""
    from hashlib import sha256
    plain = html_to_plain(content)
    if fact is None or fact.source_digest != sha256(plain.encode()).hexdigest() or fact.scene_contexts is None:
        return []
    # A visible building is scenery, not proof that a participant is inside.
    # Use sourced current visits when this chapter actually has that channel;
    # older records without it retain their existing compatibility behavior.
    visits = [item for person in [*fact.characters, *fact.local_participants]
              for item in person.location_observations or []
              if item.narrative_frame == "current" and item.evidence.strip()
              and item.evidence.strip() in plain]
    parents = {place.name: place.parent for place in fact.locations if place.parent}

    def shares_place(scene, visit):
        names = {visit.location}
        place = visit.location
        while parents.get(place) and parents[place] not in names:
            place = parents[place]
            names.add(place)
        if any(scene.location == name or scene.location in name or name in scene.location for name in names):
            return True
        quote = scene.location_evidence.strip()
        return bool(quote and (quote in visit.evidence or visit.evidence in quote))
    result = []
    for scene in fact.scene_contexts:
        if scene.narrative_frame != "current":
            continue
        if scene.location and visits and not any(shares_place(scene, item) for item in visits):
            continue
        values = {}
        for field in ("time", "location", "environment"):
            quote = getattr(scene, f"{field}_evidence").strip()
            value = getattr(scene, field)
            if field == "time":
                from app.services.memory_time import is_time_expression
                if not is_time_expression(value):
                    value = ""
            values[field] = value if value and quote and quote in plain and (field != "environment" or value in quote) else ""
            values[f"{field}_evidence"] = quote if values[field] else ""
        if any(values[field] for field in ("time", "location", "environment")):
            result.append(values)
    return result


def chapter_setting(content: str | None, fact: Any) -> dict:
    """展示本章主叙事的已抽取设定，回忆、计划和无依据的规则猜测不混入。"""
    import hashlib

    plain = html_to_plain(content)
    result = {"time": "", "location": "", "environment": "", "source": "unsynced"}
    if fact is None or not fact.source_digest or fact.source_digest != hashlib.sha256(plain.encode("utf-8")).hexdigest():
        return result
    if fact.scene_contexts is None:
        return result
    result["source"] = "extraction"
    scenes = chapter_scene_settings(content, fact)
    if scenes:
        for field in ("time", "location", "environment"):
            result[field] = scenes[-1][field]
    return result


def annotate_foreshadowing_age(
    foreshadowing: list[dict],
    current_chapter_number: int,
) -> list[dict]:
    """给待回收伏笔标注「已隔章节数」：伏笔出现章节与当前章节的差值。"""
    result: list[dict] = []
    for item in foreshadowing:
        attrs = item.get("attributes", {}) or {}
        status = str(attrs.get("status", "pending"))
        if status not in ("pending", "待回收", ""):
            continue
        # 伏笔首次出现章节：从 summary/name 里的「第X章」线索提取，缺失则 age 为 None（排最末）
        appeared = _extract_chapter_from_foreshadow(item)
        # 比当前章还晚才埋的伏笔（整本已完结的书导入后常见）：从当前写作视角
        # 尚未发生，不进「待回收」，否则会出现「第29章埋下 · 本章」这种误导标签
        if appeared is not None and appeared > current_chapter_number:
            continue
        result.append(
            {
                "name": item.get("name", "未命名伏笔"),
                "summary": (item.get("summary") or "")[:200],
                "uuid": item.get("uuid", ""),
                "appeared_chapter": appeared,
                "age_chapters": max(0, current_chapter_number - appeared) if appeared else None,
            }
        )
    # 隔得越久越靠前（最需要提醒的排最前）
    result.sort(key=lambda f: (f["age_chapters"] is None, -(f["age_chapters"] or 0)))
    return result


def _extract_chapter_from_foreshadow(item: dict) -> int | None:
    """从伏笔的 summary / name 中提取出现章节号，提取不到返回 None。"""
    first = item.get("first_chapter")
    if isinstance(first, int) and first > 0:
        return first
    texts = [str(item.get("summary", "")), str(item.get("name", ""))]
    for text in texts:
        m = re.search(r"第\s*(\d+)\s*章", text)
        if m:
            return int(m.group(1))
    return None
