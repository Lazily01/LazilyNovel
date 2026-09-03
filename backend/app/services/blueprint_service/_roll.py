"""写完一章后零 LLM 推进蓝图：进度/当前卷/伏笔状态/章纲补全。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ._materials import _plain_text


def roll_blueprint(db: Session, story_id: int, bp: dict) -> dict:
    """按章节事实推进蓝图（零 LLM，写章保存后调用）。

    - written_chapters：按数据库实际章节数
    - current_act / current_volume：按最新章号定位 acts
    - next_entry：当前卷内下一章（有章级数据）或卷末提示
    - 伏笔状态：setup ≤ 当前 → live；payoff ≤ 当前 → resolved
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
            if not vol.get("chapters") and rng and rng[1] >= rng[0] > 0:
                chs = []
                for n in range(rng[0], rng[1] + 1):
                    ch = chapters_by_num.get(n)
                    chs.append({
                        "number": n,
                        "name": (ch.title or "") if ch else "",
                        "summary": "",
                    })
                vol["chapters"] = chs

    # spec.total_chapters 与蓝图实际规划章数对齐（蓝图章纲是唯一事实源，
    # 目录/目标显示不应出现与章纲不符的数字）
    planned = sum(
        len((vol.get("chapters") or []))
        for act in bp.get("acts") or []
        for vol in (act.get("volumes") or [])
    )
    spec = bp.setdefault("spec", {})
    if planned and spec.get("total_chapters") != planned:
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
                if rng[0] <= cur_ch <= rng[1] or (cur_ch == 0 and rng == [0, 0]):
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
            if rng[0] <= cur_ch <= rng[1] or (cur_ch == 0 and rng == [0, 0]):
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
        # 当前卷无章级大纲（新规划卷）：按章号推进入口
        progress["next_entry"] = f"第{cur_ch + 1}章"
    if next_entry:
        progress["next_entry"] = next_entry

    # 伏笔状态归一：无条件按章号校正（LLM 解析常误标 status，不信它）
    # 规则：payoff ≤ 当前 → resolved；setup ≤ 当前 → live；否则 unset（未埋/计划）
    for f in bp.get("foreshadowing") or []:
        setup = f.get("setup_chapter")
        payoff = f.get("payoff_chapter")
        if payoff is not None and cur_ch >= int(payoff):
            f["status"] = "resolved"
        elif setup is not None and cur_ch >= int(setup):
            f["status"] = "live"
        else:
            f["status"] = "unset"
    return bp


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
