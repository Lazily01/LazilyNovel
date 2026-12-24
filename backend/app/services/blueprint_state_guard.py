"""轻量级蓝图连续性守卫与双路检索（吸收书童 #1323 / #1350 / #1382 的高收益内核，零重迁移）。

- #1350 latest_character_states_for_blueprint：规划第 N 章章卡时，叠加已核验的章节状态（明标出身：[作者设定] / [第N章正文已发生]）。
- #1382 check_upcoming_blueprints：第 N 章定稿后，零 LLM 扫描未来 N+1..N+5 章卡与已定稿事实（死亡/重伤/丢失）的明显冲突，并附 blueprint_hash 防误覆写。
- #1323 load_author_craft_excerpt：独立作者资料检索通道（CraftDoc），避免长篇历史正文挤掉作者核心规则。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy.orm import Session

_DEAD_RE = re.compile(r"(?:已经?|已然|当场|确认|证实)?(?:死亡|去世|身亡|阵亡|毙命|丧命|死了|葬身)")
_LOST_RE = re.compile(r"(?:烧成灰|烧毁|彻底毁掉|已经?销毁|碎成两半|丢进河里|彻底丢失)")


def blueprint_node_hash(node: dict[str, Any]) -> str:
    payload = json.dumps(
        {k: node.get(k) for k in ("number", "name", "summary", "story", "key_events", "characters")},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def load_author_craft_excerpt(db: Session, story_id: int, *, limit: int = 900) -> str:
    """独立作者资料通道：读取故事关联的 CraftDoc（DNA/节拍/确认）核心约束。"""
    try:
        from app.models.craft_doc import CraftDoc
    except Exception:  # noqa: BLE001
        return ""
    try:
        rows = (
            db.query(CraftDoc)
            .filter(CraftDoc.story_id == story_id)
            .order_by(CraftDoc.id.desc())
            .limit(4)
            .all()
        )
    except Exception:  # noqa: BLE001
        return ""
    parts: list[str] = []
    used = 0
    for row in rows:
        content = " ".join(str(getattr(row, "content", "") or "").split())
        if not content:
            continue
        title = str(getattr(row, "title", None) or getattr(row, "doc_type", "作者资料"))[:24]
        chunk = f"[{title}] {content[: min(360, limit - used)]}"
        parts.append(chunk)
        used += len(chunk)
        if used >= limit:
            break
    return "\n".join(parts)


def latest_character_states_for_blueprint(
    db: Session,
    story_id: int,
    chapter_number: int,
    base_characters: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """为章卡规划叠加 < chapter_number 的已核验状态，区分 [作者设定] 与 [第N章正文已发生]。"""
    out: list[dict[str, Any]] = []
    for c in base_characters:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        item = dict(c)
        if item.get("state"):
            item["state_source"] = "[作者设定]"
        out.append(item)

    if chapter_number <= 1:
        return out

    try:
        from shared.models.chapter import Chapter

        rows = (
            db.query(Chapter.chapter_number, Chapter.novel_content)
            .filter(Chapter.story_id == story_id, Chapter.chapter_number < chapter_number)
            .order_by(Chapter.chapter_number.desc())
            .limit(5)
            .all()
        )
    except Exception:  # noqa: BLE001
        return out

    if not rows:
        return out

    from shared.plain_text import html_to_plain

    # 轻量级状态提取：仅当已保存正文明确写到死亡/重伤/离场时附加出身标签，绝不猜测。
    for ch_no, raw in reversed(rows):
        plain = html_to_plain(raw or "")
        for item in out:
            nm = str(item["name"]).strip()
            if not nm or nm not in plain:
                continue
            for sent in re.split(r"[。！？\n]", plain):
                if nm in sent and _DEAD_RE.search(sent):
                    item["state"] = f"{nm}：{sent.strip()[:60]}"
                    item["state_source"] = f"[第{ch_no}章正文已发生]"
    return out


def check_upcoming_blueprints(
    chapter_number: int,
    finalized_text: str,
    upcoming_nodes: list[dict[str, Any]],
    canon_names: list[str],
) -> list[dict[str, Any]]:
    """第 N 章定稿后，检查未来 N+1..N+5 未写章卡是否与明确死亡/销毁事实冲突。"""
    text = (finalized_text or "").strip()
    if not text or not upcoming_nodes:
        return []

    dead_chars: dict[str, str] = {}
    destroyed_items: list[tuple[str, str]] = []
    for sent in re.split(r"[。！？\n]", text):
        s = sent.strip()
        if not s:
            continue
        if _DEAD_RE.search(s) and not re.search(r"如果|要是|以为|差点|险些|听说|梦见", s):
            for nm in canon_names:
                if nm and len(nm) >= 2 and nm in s:
                    dead_chars[nm] = s[:80]
        if _LOST_RE.search(s) and not re.search(r"如果|要是|差点|险些", s):
            m = re.search(r"(愿纸|令牌|合同|账本|借据|钥匙|玉坠|信件|照片|手机)", s)
            if m:
                destroyed_items.append((m[1], s[:80]))

    suggestions: list[dict[str, Any]] = []
    for node in upcoming_nodes:
        num = int(node.get("number") or 0)
        if not (chapter_number < num <= chapter_number + 5):
            continue
        blob = " ".join(str(node.get(k) or "") for k in ("name", "summary", "story"))
        node_hash = blueprint_node_hash(node)
        for nm, evidence in dead_chars.items():
            if nm in blob and not re.search(r"葬|墓|遗物|回忆|纪念|替.{0,3}报仇", blob):
                suggestions.append({
                    "chapter_number": num,
                    "blueprint_hash": node_hash,
                    "kind": "deceased_character_planned",
                    "entity": nm,
                    "evidence": f"[第{chapter_number}章正文已发生] {evidence}",
                    "message": f"第 {num} 章章卡仍提到「{nm}」，但第 {chapter_number} 章原文似已写明其身亡，请确认是否改为回忆/遗物或调整章卡。",
                })
        for item_name, evidence in destroyed_items:
            if item_name in blob and re.search(r"拿出|掏出|递给|点燃|打开|翻看|出示|拿着|攥着|带着|举着|握着|取出", blob):
                suggestions.append({
                    "chapter_number": num,
                    "blueprint_hash": node_hash,
                    "kind": "destroyed_item_planned",
                    "entity": item_name,
                    "evidence": f"[第{chapter_number}章正文已发生] {evidence}",
                    "message": f"第 {num} 章章卡仍计划使用「{item_name}」，但第 {chapter_number} 章已写其损毁/丢失，请确认是否另有副本或需修改。",
                })
    return suggestions


def check_story_upcoming_blueprints(
    db: Session,
    story_id: int,
    chapter_number: int,
    finalized_html: str,
) -> list[dict[str, Any]]:
    """读取作品蓝图并运行零 LLM 未来章卡冲突检查（只提醒，不自动改写蓝图）。"""
    if not story_id or chapter_number <= 0 or not (finalized_html or "").strip():
        return []
    try:
        from app.services.blueprint_service import get_story_blueprint
        from app.services.blueprint_service._schema import _contract_chapters
        from shared.models.story import Story
        from shared.plain_text import html_to_plain

        story = db.get(Story, story_id)
        if story is None:
            return []
        bp = get_story_blueprint(db, story_id)
        if not isinstance(bp, dict):
            return []
        length_type = story.length_type or "long"
        upcoming: list[dict[str, Any]] = []
        for act in bp.get("acts") or []:
            if not isinstance(act, dict):
                continue
            for node in _contract_chapters(act, length_type):
                if isinstance(node, dict):
                    upcoming.append(node)
        names: list[str] = []
        for c in bp.get("characters_state") or []:
            if isinstance(c, dict) and c.get("name"):
                names.append(str(c["name"]).strip())
        if not names:
            for c in getattr(story, "characters", None) or []:
                nm = c.get("name") if isinstance(c, dict) else getattr(c, "name", None)
                if nm:
                    names.append(str(nm).strip())
        plain = html_to_plain(finalized_html)
        return check_upcoming_blueprints(chapter_number, plain, upcoming, list(dict.fromkeys(names)))
    except Exception:  # noqa: BLE001
        return []
