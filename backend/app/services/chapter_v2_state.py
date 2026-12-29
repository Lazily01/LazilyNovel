"""v2 写章流程持久化：复用 analysis_results 表（零迁移）保存短细纲、举证审稿快照与作者豁免。

设计要点：
- 以 (story_id, analysis_type, chapter_id/chapter_number) 就地 upsert，避免高频编辑导致表膨胀；
- 章节记录尚未创建时 chapter_id 为 None，仍在 payload 内记录 chapter_number，保证建章前也能保存与读取；
- 作者豁免使用归一化指纹（category + quote + title），重新审稿后新生成的随机 finding.id 仍可命中已豁免项。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy.orm import Session

from app.models.analysis_result import AnalysisResult
from shared.models.chapter import Chapter

TYPE_SHORT_OUTLINE = "v2_short_outline"
TYPE_EVIDENCE_REVIEW = "v2_evidence_review"
TYPE_EXEMPTIONS = "v2_exemptions"

# 审稿规则版本号：规则升级后递增，旧版作者豁免不会静默吞掉新版检出的真问题，而是标记为待确认
REVIEW_RULE_VERSION = "v2.3"
MAX_EXEMPTIONS_PER_CHAPTER = 100


def compute_prose_sha256(text: str) -> str:
    """计算正文归一化哈希（忽略首尾空白），用于判断审稿快照或分支推演是否过期。"""
    normalized = (text or "").strip().replace("\r\n", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _normalize_text_for_key(raw: str, limit: int = 120) -> str:
    cleaned = re.sub(r"[\s「」“”\"'‘’。！？!?，,；;：:]+", "", str(raw or "")).lower()
    return cleaned[:limit]


def build_exemption_key(category: str, quote: str, title: str) -> str:
    """生成稳定豁免指纹，确保重新审稿产生新 finding.id 后仍能识别同一条问题。"""
    cat = str(category or "logic").strip().lower()
    q = _normalize_text_for_key(quote, 120)
    t = _normalize_text_for_key(title, 60)
    digest = hashlib.sha1(f"{cat}|{q}|{t}".encode("utf-8")).hexdigest()
    return f"ex-{digest[:12]}"


def _resolve_chapter(db: Session, story_id: int, chapter_number: int) -> Chapter | None:
    return (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
        .first()
    )


def _safe_load_payload(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _find_record(
    db: Session,
    story_id: int,
    chapter_number: int,
    analysis_type: str,
    chapter: Chapter | None = None,
) -> AnalysisResult | None:
    ch = chapter if chapter is not None else _resolve_chapter(db, story_id, chapter_number)
    if ch is not None:
        row = (
            db.query(AnalysisResult)
            .filter(
                AnalysisResult.story_id == story_id,
                AnalysisResult.analysis_type == analysis_type,
                AnalysisResult.chapter_id == ch.id,
            )
            .order_by(AnalysisResult.id.desc())
            .first()
        )
        if row is not None:
            return row
    # 兜底：建章前写入的记录 chapter_id=None，按 payload.chapter_number 查找
    candidates = (
        db.query(AnalysisResult)
        .filter(
            AnalysisResult.story_id == story_id,
            AnalysisResult.analysis_type == analysis_type,
            AnalysisResult.chapter_id.is_(None),
        )
        .order_by(AnalysisResult.id.desc())
        .limit(50)
        .all()
    )
    for row in candidates:
        payload = _safe_load_payload(row.payload)
        if int(payload.get("chapter_number") or 0) == chapter_number:
            return row
    return None


def _upsert_record(
    db: Session,
    story_id: int,
    chapter_number: int,
    analysis_type: str,
    *,
    summary: str,
    payload: dict[str, Any],
    findings_count: int = 0,
) -> AnalysisResult:
    ch = _resolve_chapter(db, story_id, chapter_number)
    row = _find_record(db, story_id, chapter_number, analysis_type, chapter=ch)
    data = {**payload, "chapter_number": chapter_number}
    encoded = json.dumps(data, ensure_ascii=False)
    if row is None:
        row = AnalysisResult(
            story_id=story_id,
            chapter_id=ch.id if ch else None,
            analysis_type=analysis_type,
            summary=summary[:500],
            payload=encoded,
            findings_count=findings_count,
        )
        db.add(row)
    else:
        if ch is not None and row.chapter_id is None:
            row.chapter_id = ch.id
        row.summary = summary[:500]
        row.payload = encoded
        row.findings_count = findings_count
    db.flush()
    return row


def annotate_findings_with_exemptions(
    findings: list[dict[str, Any]],
    exemptions: list[dict[str, Any]],
    *,
    current_rule_version: str = REVIEW_RULE_VERSION,
) -> list[dict[str, Any]]:
    """为审稿结果打上稳定豁免指纹与 exempted / exempted_stale 状态。

    旧版本规则下忽略的问题，在规则升级后不会静默隐藏，而是标为 exempted_stale=True，
    方便作者一键确认沿用或重新排查。
    """
    exempt_map: dict[str, dict[str, Any]] = {
        str(e.get("key") or ""): e
        for e in exemptions
        if isinstance(e, dict) and e.get("key")
    }
    annotated: list[dict[str, Any]] = []
    for f in findings:
        if not isinstance(f, dict):
            continue
        item = dict(f)
        if item.get("severity") == "pass":
            item["exemption_key"] = ""
            item["exempted"] = False
            item["exempted_stale"] = False
            annotated.append(item)
            continue
        key = str(item.get("exemption_key") or "").strip() or build_exemption_key(
            str(item.get("category") or "logic"),
            str(item.get("quote") or ""),
            str(item.get("title") or ""),
        )
        item["exemption_key"] = key
        matched = exempt_map.get(key)
        if matched is not None:
            saved_ver = str(matched.get("rule_version") or "v2.0")
            if saved_ver == current_rule_version:
                item["exempted"] = True
                item["exempted_stale"] = False
            else:
                item["exempted"] = False
                item["exempted_stale"] = True
                item["exempted_prev_version"] = saved_ver
            if matched.get("reason"):
                item["exemption_reason"] = str(matched["reason"])
        else:
            item["exempted"] = False
            item["exempted_stale"] = False
        annotated.append(item)
    return annotated


def chapter_plan_signature(db: Session, story_id: int, chapter_number: int) -> str:
    """只比较本章章纲。滚动游标、其他章改动都不应令本章失效。"""
    from app.services.blueprint_service import get_story_blueprint
    from app.services.chapter_v2_pipeline import _extract_outline_leaf, _find_blueprint_neighbors
    from shared.models.story import Story

    story = db.get(Story, story_id)
    bp = get_story_blueprint(db, story_id) or {}
    node, _, _ = _find_blueprint_neighbors(bp, chapter_number, bp.get("length_type") or story.length_type or "long")
    fields = ("name", "summary", "story", "cause", "goal", "choice", "cost", "effect", "complication",
              "purpose", "role", "pov_character", "key_events", "start_state", "end_state", "must_avoid", "suspense_hook")
    source = {k: node[k] for k in fields if node.get(k)}
    if not (node.get("story") or node.get("summary")):
        source["leaf"] = _extract_outline_leaf(story, chapter_number)
    return compute_prose_sha256(json.dumps(source, ensure_ascii=False, sort_keys=True))


def get_short_outline_state(db: Session, story_id: int, chapter_number: int) -> dict[str, Any]:
    from app.services.chapter_v2_pipeline import normalize_short_outline

    row = _find_record(db, story_id, chapter_number, TYPE_SHORT_OUTLINE)
    if row is None:
        return {"items": [], "guidance": "", "upcoming_preview": ""}
    payload = _safe_load_payload(row.payload)
    if payload.get("items") and payload.get("plan_signature") != chapter_plan_signature(db, story_id, chapter_number):
        # 旧版未附章纲的记录也保留，让作者核对后显式重用，不能直接拿来写章。
        return {"items": [], "guidance": "", "upcoming_preview": "",
                "stale_items": normalize_short_outline(payload["items"]), "stale_guidance": payload.get("guidance", "")}
    return {
        "items": normalize_short_outline(payload.get("items") or []),
        "guidance": str(payload.get("guidance") or "")[:800],
        "upcoming_preview": str(payload.get("upcoming_preview") or "")[:1200],
    }


def save_short_outline_state(
    db: Session,
    story_id: int,
    chapter_number: int,
    items: list[dict[str, Any]],
    *,
    guidance: str | None = None,
    upcoming_preview: str | None = None,
) -> dict[str, Any]:
    from app.services.chapter_v2_pipeline import normalize_short_outline

    prev = get_short_outline_state(db, story_id, chapter_number)
    cleaned = normalize_short_outline(items)
    next_guidance = prev["guidance"] if guidance is None else str(guidance or "")[:800]
    next_preview = prev["upcoming_preview"] if upcoming_preview is None else str(upcoming_preview or "")[:1200]
    payload = {
        "items": cleaned,
        "plan_signature": chapter_plan_signature(db, story_id, chapter_number),
        "guidance": next_guidance,
        "upcoming_preview": next_preview,
    }
    _upsert_record(
        db,
        story_id,
        chapter_number,
        TYPE_SHORT_OUTLINE,
        summary=f"第{chapter_number}章短细纲（{len(cleaned)} 条）",
        payload=payload,
        findings_count=len(cleaned),
    )
    return payload


def get_chapter_exemptions(db: Session, story_id: int, chapter_number: int) -> list[dict[str, Any]]:
    row = _find_record(db, story_id, chapter_number, TYPE_EXEMPTIONS)
    if row is None:
        return []
    payload = _safe_load_payload(row.payload)
    items = payload.get("items")
    if not isinstance(items, list):
        return []
    return [it for it in items if isinstance(it, dict) and str(it.get("key") or "").strip()]


def add_chapter_exemption(
    db: Session,
    story_id: int,
    chapter_number: int,
    *,
    category: str,
    quote: str,
    title: str,
    reason: str = "",
) -> dict[str, Any]:
    existing = get_chapter_exemptions(db, story_id, chapter_number)
    key = build_exemption_key(category, quote, title)
    entry = {
        "key": key,
        "category": str(category or "logic").strip().lower(),
        "title": " ".join(str(title or "").split())[:60],
        "quote": str(quote or "").strip()[:200],
        "reason": " ".join(str(reason or "").split())[:200],
        "rule_version": REVIEW_RULE_VERSION,
    }
    next_items = [it for it in existing if it.get("key") != key]
    next_items.append(entry)
    next_items = next_items[-MAX_EXEMPTIONS_PER_CHAPTER:]
    _upsert_record(
        db,
        story_id,
        chapter_number,
        TYPE_EXEMPTIONS,
        summary=f"第{chapter_number}章审稿豁免（{len(next_items)} 条）",
        payload={"items": next_items},
        findings_count=len(next_items),
    )
    return {"key": key, "items": next_items}


def remove_chapter_exemption(
    db: Session,
    story_id: int,
    chapter_number: int,
    key: str,
) -> list[dict[str, Any]]:
    existing = get_chapter_exemptions(db, story_id, chapter_number)
    next_items = [it for it in existing if str(it.get("key") or "") != key]
    _upsert_record(
        db,
        story_id,
        chapter_number,
        TYPE_EXEMPTIONS,
        summary=f"第{chapter_number}章审稿豁免（{len(next_items)} 条）",
        payload={"items": next_items},
        findings_count=len(next_items),
    )
    return next_items


def get_evidence_review_state(db: Session, story_id: int, chapter_number: int) -> dict[str, Any] | None:
    row = _find_record(db, story_id, chapter_number, TYPE_EVIDENCE_REVIEW)
    if row is None:
        return None
    payload = _safe_load_payload(row.payload)
    if not isinstance(payload.get("findings"), list):
        return None
    exemptions = get_chapter_exemptions(db, story_id, chapter_number)
    payload["findings"] = annotate_findings_with_exemptions(payload["findings"], exemptions)
    payload["chapter"] = int(payload.get("chapter") or chapter_number)
    return payload


def save_evidence_review_state(
    db: Session,
    story_id: int,
    chapter_number: int,
    review: dict[str, Any],
    *,
    prose_sha256: str = "",
) -> dict[str, Any]:
    exemptions = get_chapter_exemptions(db, story_id, chapter_number)
    findings = annotate_findings_with_exemptions(
        list(review.get("findings") or []),
        exemptions,
    )
    payload = {
        "chapter": chapter_number,
        "summary": str(review.get("summary") or "")[:200],
        "findings": findings,
        "dropped_unverified": int(review.get("dropped_unverified") or 0),
        "hygiene": list(review.get("hygiene") or []),
        "rule_version": REVIEW_RULE_VERSION,
        "prose_sha256": prose_sha256 or str(review.get("prose_sha256") or ""),
        "reviewer_model": str(review.get("reviewer_model") or "")[:80],
        "reviewer_name": str(review.get("reviewer_name") or "")[:80],
        "writer_model": str(review.get("writer_model") or "")[:80],
        "same_as_writer": review.get("same_as_writer"),
    }
    issue_count = sum(1 for f in findings if f.get("severity") != "pass" and not f.get("exempted"))
    _upsert_record(
        db,
        story_id,
        chapter_number,
        TYPE_EVIDENCE_REVIEW,
        summary=payload["summary"] or f"第{chapter_number}章举证审稿（{issue_count} 条待核对）",
        payload=payload,
        findings_count=issue_count,
    )
    return payload


def get_v2_chapter_state(db: Session, story_id: int, chapter_number: int) -> dict[str, Any]:
    """一次读取该章已持久化的短细纲、最新举证审稿快照、作者豁免与记忆纠错锚点。"""
    from shared.models.story import Story
    from shared.plain_text import html_to_plain

    outline = get_short_outline_state(db, story_id, chapter_number)
    review = get_evidence_review_state(db, story_id, chapter_number)
    exemptions = get_chapter_exemptions(db, story_id, chapter_number)
    ch = _resolve_chapter(db, story_id, chapter_number)
    source_digest = ""
    if ch is not None and ch.novel_content:
        plain = html_to_plain(ch.novel_content)
        source_digest = hashlib.sha256(plain.encode("utf-8")).hexdigest()

    bp: dict = {}
    canon_names: list[str] = []
    try:
        from app.services.blueprint_service import get_story_blueprint
        from app.services.chapter_v2_pipeline import _parse_profile_characters

        bp = get_story_blueprint(db, story_id) or {}
        story = db.get(Story, story_id)
        profile_chars = _parse_profile_characters(getattr(story, "character_profiles", None))
        for src in (bp.get("characters_state") or [], profile_chars):
            for c in src:
                if isinstance(c, dict):
                    nm = str(c.get("name") or "").strip()
                    if nm and nm not in canon_names:
                        canon_names.append(nm)
    except Exception:  # noqa: BLE001 角色列表缺失不阻塞状态读取
        pass

    from app.services.reading_check import reading_report

    return {
        "reading_report": reading_report(db, story_id, chapter_number, bp, canon_names),
        "chapter": chapter_number,
        "chapter_id": ch.id if ch is not None else None,
        "source_digest": source_digest,
        "canon_names": canon_names,
        "plan_signature": chapter_plan_signature(db, story_id, chapter_number),
        "short_outline": outline["items"],
        "stale_items": outline.get("stale_items", []),
        "stale_guidance": outline.get("stale_guidance", ""),
        "guidance": outline["guidance"],
        "upcoming_preview": outline["upcoming_preview"],
        "review": review,
        "exemptions": exemptions,
    }
