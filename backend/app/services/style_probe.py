"""300 字试笔：同一作品/章纲，用 1-2 个声线各生成一段开头，供作者先验声线再写全章。"""
from __future__ import annotations

import asyncio
from typing import Any

from app.core.logging import get_logger
from app.services.conversation_tools.textutils import _leaf_texts, _split_chapter_node
from app.services.outline_service import parse_outline
from app.services.style_constraint_schema import parse_constraint
from app.services.writing_packs import build_constraint, get_pack

logger = get_logger("services.style_probe")

# 当前作品使用「贴样章/自定义配方」而非内置包时的候选占位 id（只预览，不可被「采用」覆盖）
CURRENT_VOICE_ID = "__current__"

# 题材 → 推荐声线（用于「试笔」第二候选；第一候选始终是作品当前文风包）
_GENRE_DEFAULT_PACKS: tuple[tuple[str, str], ...] = (
    ("悬疑", "suspense-mystery"),
    ("推理", "suspense-mystery"),
    ("灵异", "suspense-mystery"),
    ("科幻", "scifi-apocalypse"),
    ("末世", "scifi-apocalypse"),
    ("玄幻", "xuanhuan-levelup"),
    ("仙侠", "xianxia-classical"),
    ("古言", "guyan-elegant"),
    ("女频", "romance-sweet"),
    ("言情", "romance-sweet"),
    ("都市", "tomato-fast"),
)

def _read_constraint(story) -> dict[str, Any]:
    return parse_constraint(getattr(story, "style_constraint", None))

def _has_custom_voice(constraint: dict[str, Any]) -> bool:
    """是否带有作者样章/自定义配方（即便同时有 style_pack_id，当前写作也会优先注入它）。"""
    profile = constraint.get("style_profile")
    has_profile = isinstance(profile, dict) and bool(profile.get("extracted") or profile.get("recipe"))
    return bool(str(constraint.get("sample_excerpt") or "").strip() or has_profile)


def default_probe_packs(story) -> list[str]:
    """两个候选：作品当前声线 + 按题材推荐的对比声线（不足则用通用备选）。"""
    constraint = _read_constraint(story)
    current = str(constraint.get("style_pack_id") or "").strip()
    if _has_custom_voice(constraint):
        # 贴样章/自定义配方：即便同时有包 id，当前写作也会优先注入样章，必须作为第一候选
        current = CURRENT_VOICE_ID
    elif not (current and get_pack("styles", current)):
        # 旧版仅存 tone/rules 的约束也算当前声线；完全没选文风的才跳过当前候选
        has_legacy_style = bool(constraint.get("tone") or constraint.get("rules") or constraint.get("params"))
        current = CURRENT_VOICE_ID if has_legacy_style else ""
    genre = str(getattr(story, "genre", "") or "")
    recommended = ""
    for key, pid in _GENRE_DEFAULT_PACKS:
        if key in genre:
            recommended = pid
            break
    if not recommended:
        recommended = "tomato-fast"
    candidates: list[str] = []
    for pid in (current, recommended, "literary-restraint", "tomato-fast", "suspense-mystery"):
        valid = pid == CURRENT_VOICE_ID or bool(pid and get_pack("styles", pid))
        if valid and pid not in candidates:
            candidates.append(pid)
        if len(candidates) >= 2:
            break
    return candidates

def _chapter_seed(story) -> tuple[str, str]:
    node_text = ""
    try:
        raw_plots = getattr(story, "plots", None)
        if raw_plots:
            leaves = _leaf_texts(parse_outline(raw_plots))
            if leaves:
                node_text = leaves[0]
    except Exception:  # noqa: BLE001
        node_text = ""
    title, summary = _split_chapter_node(node_text) if node_text else ("", "")
    title = title or str(getattr(story, "title", "") or "第一章")
    summary = summary or str(getattr(story, "description", "") or "")[:180]
    return title, summary

async def probe_style_openings(
    story,
    cfg,
    *,
    style_pack_ids: list[str] | None = None,
    words: int = 300,
    style_layer: str = "",
    chapter_title: str = "",
    chapter_summary: str = "",
    style_baseline: str = "",
) -> list[dict[str, Any]]:
    """并行生成 1-3 个声线候选开头（约 300 字），不落库、不影响正式章节。"""
    from app.services.chapter_writer import stream_chapter_body
    from app.services.conversation_tools.writing._context import _style_sources

    words = max(150, min(int(words or 300), 600))
    constraint = _read_constraint(story)
    platform_pack_id = str(constraint.get("platform_pack_id") or "")
    genre = str(getattr(story, "genre", "") or "")
    audience = str(getattr(story, "audience", "") or "")
    title, summary = _chapter_seed(story)
    title = chapter_title.strip() or title
    summary = chapter_summary.strip() or summary

    packs: list[str] = []
    for raw_pid in (style_pack_ids or default_probe_packs(story)):
        pid = str(raw_pid or "").strip()
        valid = pid == CURRENT_VOICE_ID or bool(pid and get_pack("styles", pid))
        if valid and pid not in packs:
            packs.append(pid)
    packs = packs[:3]
    if not packs:
        return []
    guidance = f"这是 {words} 字试笔：只写本章开头（约 {words} 字），在冲突或悬念处停笔；不要写完整章，不要标题。"

    async def _run(pid: str) -> dict[str, Any]:
        current_pack = str(constraint.get("style_pack_id") or "").strip()
        has_custom = _has_custom_voice(constraint)
        uses_story_constraint = pid == CURRENT_VOICE_ID or (
            not has_custom
            and pid == current_pack
            and bool(constraint.get("rules") or constraint.get("params") or constraint.get("tone"))
        )
        is_current = uses_story_constraint
        style_name = pid
        try:
            if uses_story_constraint:
                # 当前声线按作品真实快照预览（含 tuning_rules、旧快照参数），与落库后实际写作同源
                candidate_constraint = dict(constraint)
                pack = get_pack("styles", pid) or {}
                style_name = str(constraint.get("tone") or pack.get("name") or "当前声线")
            else:
                pack = get_pack("styles", pid) or {}
                style_name = str(pack.get("name") or pid)
                candidate_constraint = build_constraint(
                    tone=style_name, style_pack_id=pid, platform_pack_id=platform_pack_id,
                ) or {"style_pack_id": pid, "tone": style_name}
            note, profile = _style_sources(
                candidate_constraint, style_layer, scene_hint=f"{title}\n{summary}", genre=genre,
            )
            text = await stream_chapter_body(
                cfg,
                chapter_title=title,
                chapter_summary=summary,
                style_note=note,
                style_profile=profile,
                style_layer=style_layer,
                style_baseline=style_baseline,
                style_reference="",
                prev_ending="",
                prev_source_excerpt="",
                author_request="",
                guidance=guidance,
                genre=genre,
                audience=audience,
                anchors="",
                beats="",
                is_first_chapter=True,
                mode_rules="",
                literary=False,
                target_words=words,
                contract_block="",
                contract=None,
                on_chunk=None,
                run_quality_gate=False,
            )
            text = (text or "").strip()
            return {
                "style_pack_id": pid,
                "style_name": style_name,
                "is_current": is_current,
                "text": text,
                "chars": len(text),
            }
        except Exception as exc:  # noqa: BLE001 某个声线试笔失败不拖垮其他候选
            logger.warning("试笔失败 story=%s pack=%s: %s", getattr(story, "id", "-"), pid, exc)
            return {
                "style_pack_id": pid,
                "style_name": style_name,
                "is_current": is_current,
                "text": "",
                "chars": 0,
                # 不把上游异常原文（可能含端点/内部信息）直接回给前端
                "error": "该声线试笔失败，请稍后重试",
            }

    async def _run_with_timeout(pid: str) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(_run(pid), timeout=110)
        except (asyncio.TimeoutError, TimeoutError):
            pack = get_pack("styles", pid) or {}
            has_custom = _has_custom_voice(constraint)
            is_current = pid == CURRENT_VOICE_ID or (
                not has_custom and pid == str(constraint.get("style_pack_id") or "").strip()
            )
            return {
                "style_pack_id": pid,
                "style_name": (
                    str(constraint.get("tone") or pack.get("name") or "当前声线")
                    if is_current else str(pack.get("name") or pid)
                ),
                "is_current": is_current,
                "text": "",
                "chars": 0,
                "error": "该声线试笔超时，请稍后重试",
            }

    return list(await asyncio.gather(*(_run_with_timeout(pid) for pid in packs)))
