"""写完一章后零 LLM 推进蓝图：进度/当前卷/章纲补全。"""
from __future__ import annotations

import asyncio
from copy import deepcopy

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.continuity import state_evidence
from app.services.story_progress import fingerprint, track_row, tracks_for
from ._schema import _contract_chapters
from ._materials import _plain_text

logger = get_logger("services.blueprint.roll")


def roll_blueprint(db: Session, story_id: int, bp: dict) -> dict:
    """按章节事实推进蓝图（零 LLM，写章保存后调用）。

    - written_chapters：按数据库实际章节数
    - current_act / current_volume：按最新章号定位 acts
    - next_entry：当前卷内下一章（有章级数据）或卷末提示
    - 伏笔状态：保留现值；计划章号不能证明正文已埋或已收
    - characters_state / ability_state：不在此滚动（属卷末 AI 回填），仅保持
    """
    from shared.models.chapter import Chapter

    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    # 只统计有正文的章（一句话建书会预建空章占位，空章不算"已写"）
    written_chs = [c for c in chapters if _plain_text(c.novel_content or "").strip()]
    written = len(written_chs)
    progress = bp.setdefault("progress", {})
    progress["written_chapters"] = written

    # 当前章号：最近一个有内容的章
    cur_ch = written_chs[-1].chapter_number if written_chs else 0
    progress["latest_chapter"] = cur_ch
    tracks = tracks_for(bp)
    cards = {c.get("number"): c for act in bp.get("acts", [])
             for c in _contract_chapters(act, bp.get("length_type", "long"))}
    names = [str(c.get("name") or "") for c in bp.get("characters_state") or [] if isinstance(c, dict)]
    # 滑窗可由已保存正文重建。计划指纹与原文变化证据分存，防止把设计当成事实。
    progress["recent_chapters"] = [
        {"chapter": ch.chapter_number, "version": getattr(ch, "content_version", None),
         "tracks": track_row(tracks, body),
         "state_evidence": state_evidence(body, names),
         "planned_conflict": fingerprint(cards.get(ch.chapter_number, {}))}
        for ch in written_chs[-5:] if (body := _plain_text(ch.novel_content or ""))
    ]

    # 缺失章级数据补全：蓝图必须展示整本书章纲——卷级只有 range 没有章级
    # 时，按 range 生成占位章；已写章的真实标题从 chapters 表带出（零 LLM）。
    chapters_by_num = {c.chapter_number: c for c in chapters}
    for act in bp.get("acts") or []:
        rng = act.get("range") or [0, 0]
        vols = act.get("volumes") or []
        if not vols and rng and rng[1] >= rng[0] > 0:
            act["volumes"] = [{
                "name": str(act.get("name") or ""),
                "range": rng,
                "goal": "",
                "climax": str(act.get("climax") or ""),
                "next_entry": "",
                "chapters": [],
            }]
            vols = act["volumes"]
        for vol in vols:
            vol_range = vol.get("range") or rng
            if not vol.get("chapters") and vol_range and vol_range[1] >= vol_range[0] > 0:
                chs = []
                for n in range(vol_range[0], vol_range[1] + 1):
                    ch = chapters_by_num.get(n)
                    chs.append({
                        "number": n,
                        "name": (ch.title or "") if ch else "",
                        "summary": "",
                    })
                vol["chapters"] = chs

    # 全书目标与首批已规划章数不是一回事。长篇先规划 10 章、目标 100 章时，
    # 写后滚动不能把作者的 100 章目标悄悄改成 10 章。
    planned = sum(
        len((vol.get("chapters") or []))
        for act in bp.get("acts") or []
        for vol in (act.get("volumes") or [])
    )
    spec = bp.setdefault("spec", {})
    if planned:
        spec["planned_chapters"] = planned
        if not isinstance(spec.get("total_chapters"), int) or spec["total_chapters"] < planned:
            spec["total_chapters"] = planned

    # 定位当前 act / volume（acts 三层：act.volumes[].chapters；两层：act.chapters）
    current_act_name = ""
    current_volume_name = ""
    next_entry = ""
    for act in bp.get("acts") or []:
        volumes = act.get("volumes") or []
        if volumes:
            for vol in volumes:
                rng = vol.get("range") or [0, 0]
                if rng[0] <= cur_ch <= rng[1] or (cur_ch == 0 and rng[0] == 1):
                    current_act_name = str(act.get("name") or "")
                    current_volume_name = str(vol.get("name") or "")
                    nxt = _next_chapter_entry(vol.get("chapters") or [], cur_ch)
                    if nxt:
                        next_entry = nxt
                    break
            if current_act_name:
                break
        else:
            rng = act.get("range") or [0, 0]
            if rng[0] <= cur_ch <= rng[1] or (cur_ch == 0 and rng[0] == 1):
                current_act_name = str(act.get("name") or "")
                current_volume_name = current_act_name
                nxt = _next_chapter_entry(act.get("chapters") or [], cur_ch)
                if nxt:
                    next_entry = nxt
                break

    if not current_act_name and bp.get("acts"):
        last = bp["acts"][-1]
        current_act_name = str(last.get("name") or "")
        # 写超规划范围：当前卷回退到最后一卷（防 current_volume 悬空）
        vols = last.get("volumes") or []
        if vols:
            current_volume_name = str(vols[-1].get("name") or "")
        else:
            current_volume_name = current_act_name
    progress["current_act"] = current_act_name
    progress["current_volume"] = current_volume_name
    if next_entry:
        progress["next_entry"] = next_entry
    elif cur_ch:
        if planned and cur_ch >= planned:
            progress["next_entry"] = (
                f"待规划第{planned + 1}章"
                if spec.get("total_chapters", planned) > planned
                else "规划章节已写完，结局待核"
            )
        else:
            progress["next_entry"] = f"第{cur_ch + 1}章"
    return bp


def sync_blueprint_progress(story_id: int) -> dict | None:
    """写章提交后独立事务滚动进度；冲突时从最新版重算，不覆盖作者修改。"""
    from app.core.database import SessionLocal
    from app.exceptions import Conflict

    from ._store import get_story_blueprint, save_story_blueprint

    for attempt in range(3):
        with SessionLocal() as db:
            bp = get_story_blueprint(db, story_id)
            if bp is None:
                return None
            before = deepcopy(bp)
            rolled = roll_blueprint(db, story_id, bp)
            if rolled == before:
                return rolled
            try:
                save_story_blueprint(
                    db, story_id, rolled, base_version=int(before.get("version") or 0),
                )
                db.commit()
                return rolled
            except Conflict:
                db.rollback()
                if attempt == 2:
                    raise
    return None


async def sync_blueprint_progress_after_commit(story_id: int) -> None:
    """异步写工具提交正文后调用；派生进度失败不可误报正文保存失败。"""
    try:
        await asyncio.to_thread(sync_blueprint_progress, story_id)
    except Exception as exc:  # noqa: BLE001 正文已提交，弹窗加载时仍可兜底刷新
        logger.warning("写后蓝图进度同步失败 story=%s: %s", story_id, exc)


def _next_chapter_entry(chapters: list, cur_ch: int) -> str:
    """当前卷内下一章的标题+概要（写章注入用）。"""
    nxt = None
    for c in chapters:
        if c.get("number") and c["number"] > cur_ch:
            nxt = c
            break
    if not nxt:
        return ""
    name = str(nxt.get("name") or "")
    summary = str(nxt.get("summary") or "")
    if summary:
        name += f"：{summary[:60]}"
    return name
