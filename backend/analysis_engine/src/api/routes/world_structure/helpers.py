"""Module-level helpers for world structure routes."""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import json
import logging

logger = logging.getLogger("src.api.routes.world_structure")


async def _redetect_genre(novel_id: str, agent) -> None:
    """Re-detect genre from first 10 chapter texts using updated keyword lists.

    This fixes genre misdetection for novels analyzed with older keyword lists
    (e.g., Water Margin classified as 'fantasy' due to broad single-char keywords).
    """
    from sqlalchemy import select

    from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact
    from src.db.database import async_session
    from src.models.chapter_fact import ChapterFact

    ws = agent.structure
    if ws is None:
        return

    # Reset genre detection state
    ws.novel_genre_hint = None
    if hasattr(agent, "_genre_scores"):
        del agent._genre_scores

    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    AnalyzerChapter.chapter_num,
                    AnalyzerChapter.content,
                    AnalyzerChapterFact.fact_json,
                )
                .join(
                    AnalyzerChapterFact,
                    (AnalyzerChapter.id == AnalyzerChapterFact.chapter_id)
                    & (AnalyzerChapter.novel_id == AnalyzerChapterFact.novel_id),
                )
                .where(
                    AnalyzerChapter.novel_id == novel_id,
                    AnalyzerChapter.chapter_num <= 10,
                )
                .order_by(AnalyzerChapter.chapter_num)
            )
        ).all()

    for chapter_num, chapter_text, fact_json in rows:
        chapter_text = chapter_text or ""
        fact = ChapterFact.model_validate({**fact_json, "chapter_id": chapter_num, "novel_id": novel_id})
        agent._detect_genre(chapter_text, fact)

    # Also recalculate spatial scale
    ws.spatial_scale = agent._detect_spatial_scale()

    logger.info(
        "Re-detected genre=%s, scale=%s for novel %s",
        ws.novel_genre_hint, ws.spatial_scale, novel_id,
    )


def _compute_hierarchy_diff(
    old: dict[str, str],
    new: dict[str, str],
    known_locations: set[str] | None = None,
) -> list[dict]:
    """Compute the diff between old and new location_parents mappings.

    Each change includes ``auto_select`` indicating whether it should be
    checked by default in the UI.  Rules:
    - "removed" → always false (removals are usually regressions)
    - "changed" where the child name contains the old parent → false
      (name-containment relationships should not be broken)
    - "added" / "changed" where new_parent is not a known location → false
      (prevents character names and non-location entities from becoming parents)
    """
    changes: list[dict] = []
    all_keys = sorted(set(old) | set(new))
    for loc in all_keys:
        old_p = old.get(loc)
        new_p = new.get(loc)
        if old_p == new_p:
            continue
        if old_p is None:
            change_type = "added"
        elif new_p is None:
            change_type = "removed"
        else:
            change_type = "changed"

        # Determine auto_select
        auto_select = True
        reason = ""
        if change_type == "removed":
            auto_select = False
            reason = "移除现有父级关系通常是回退"
        elif change_type == "changed" and old_p and old_p in loc:
            # Child name contains old parent (e.g., 中心区的南边 contains 中心区)
            auto_select = False
            reason = f"地点名包含原父级「{old_p}」"
        elif new_p and known_locations and new_p not in known_locations:
            auto_select = False
            reason = f"新父级「{new_p}」不是已知地点"

        changes.append({
            "location": loc,
            "old_parent": old_p,
            "new_parent": new_p,
            "change_type": change_type,
            "auto_select": auto_select,
            "reason": reason,
        })

    # Sort: added first, then changed, then removed
    type_order = {"added": 0, "changed": 1, "removed": 2}
    changes.sort(key=lambda c: (type_order.get(c["change_type"], 9), c["location"]))
    return changes


def _count_roots(parents: dict[str, str]) -> tuple[int, list[str]]:
    """Count root nodes (parents that are not children of anything)."""
    children = set(parents.keys())
    parent_set = set(parents.values())
    roots = sorted(parent_set - children)
    return len(roots), roots


def _sse(stage: str, message: str, **extra) -> str:
    """Format an SSE event line.

    `default=str`：extra 里可能夹带非 JSON 原生类型（典型是版本历史的
    `created_at` / `timestamp` 这类 datetime）。SSE 只是进度通道，字符串化
    完全够用，**绝不能让它把整轮重建判定为失败**。

    2026-09-12 实测：重建已完成、数据已 `apply_to_world_structure()` 落盘，
    却因为最后一条 history 事件序列化失败而对外报「重建失败」——
    这种"假失败"比真失败更误导人。
    """
    payload = {"stage": stage, "message": message, **extra}
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
