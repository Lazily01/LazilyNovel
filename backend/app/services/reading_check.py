"""每三章按已保存正文即时计算。不触发模型，不使用后续章节的正文。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.services.blueprint_service._schema import _contract_chapters
from app.services.continuity import check_continuity, future_locations
from app.services.prose_hygiene_lint import recurring_phrases
from app.services.story_progress import movement, tracks_for
from shared.models.chapter import Chapter
from shared.plain_text import html_to_plain


def reading_report(db: Session, story_id: int, number: int, bp: dict, names: list[str]) -> dict | None:
    if number < 3 or number % 3:
        return None
    rows = (
        db.query(Chapter.chapter_number, Chapter.novel_content)
        .filter(
            Chapter.story_id == story_id,
            Chapter.chapter_number.between(number - 3, number),
        )
        .all()
    )
    chapters = {i: html_to_plain(raw or "").strip() for i, raw in rows}
    start = number - 2
    window = [chapters.get(i, "") for i in range(start, number + 1)]
    if not all(window):
        return None
    progress = []
    for t in tracks_for(bp):
        if not t["signals"] and not t["setbacks"]:
            continue
        evidence = [movement(t, body) for body in window]
        hits = [f"第{i}章{r['direction']}线索「{r['quote']}」" for i, r in enumerate(evidence, start) if r["quote"]]
        progress.append(t["name"] + " · " + ("，".join(hits) or "近三章未找到变化线索，可核对是否在铺垫。"))
    phrases = recurring_phrases(window, names)
    repeats = [f"“{x['term']}”出现 {x['count']} 次，每千字约 {x['per_thousand']} 次。" for x in phrases[:5]]
    issues = []
    nodes = {
        int(n["number"]): n
        for a in bp.get("acts") or []
        for n in _contract_chapters(a, bp.get("length_type", "long"))
        if isinstance(n, dict) and str(n.get("number", "")).isdigit()
    }
    anchor_parts = [str(bp.get("premise") or "")]
    for rule in bp.get("world_rules") or []:
        anchor_parts.append(str(rule))
    for ch_state in bp.get("characters_state") or []:
        if isinstance(ch_state, dict):
            anchor_parts.append(f"{ch_state.get('name', '')} {ch_state.get('role', '')}")
    anchor_text = "\n".join(p for p in anchor_parts if p)
    for i, body in enumerate(window, start):
        current = nodes.get(i, {})
        future = future_locations(
            [nodes[j] for j in range(i + 1, i + 6) if j in nodes],
            str(current.get("story") or current.get("summary") or ""),
        )
        history = [chapters.get(k, "") for k in range(max(1, number - 3), i)]
        for f in check_continuity(body, history, names, future, anchor_text=anchor_text):
            issues.append(f"第{i}章 · {f['title']}「{f['quote'][:48]}」")
    sections = []
    if progress:
        sections.append({"title": "主线进展", "lines": progress})
    sections.append({"title": "表达习惯", "lines": repeats or ["未见明显跨章高频表达。"]})
    sections.append({"title": "连续性待核对", "lines": issues[:6] or ["快速检查未发现明显冲突，仍可运行举证审稿。"]})
    return {"start": start, "end": number, "sections": sections}
