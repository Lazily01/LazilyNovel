"""作品体检报告：全书健康检查（零 LLM）。

伏笔埋收 / 角色消失 / 字数异常 / 章节缺口 —— 全部确定性计算，
红（问题）/ 黄（预警）/ 绿（正常）三色，写作 50 章后作为第一手健康仪表。
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from shared.models.chapter import Chapter
from shared.text_stats import count_content_words
from app.services import blueprint_service, story_service


def _html_to_text(html: str) -> str:
    from shared.plain_text import html_to_plain
    return html_to_plain(html)


# 「已埋」不能只看章号到了：这些高频虚词 bigram 会把任何正文都算成命中。
_SEED_STOP_BIGRAMS = frozenset({
    "一个", "没有", "什么", "自己", "这个", "那个", "可能", "已经", "还是",
    "就是", "不是", "我们", "他们", "她们", "因为", "所以", "但是", "如果",
    "然后", "以及", "之后", "之前", "里面", "外面", "时候", "地方", "东西",
    "事情", "起来", "出来", "过来", "上去", "下去", "来自", "但是", "只是",
})


def _seed_coverage(seed: str, text: str) -> float:
    """伏笔种子在埋设章正文里的字符 bigram 覆盖率（0~1，确定性、零 LLM）。

    不是语义判断，只回答「计划里提到的关键短语，正文到底写了没有」。
    """
    if not text:
        return 0.0
    runs = re.findall(r"[\u4e00-\u9fff]{2,}", seed)
    grams = {
        run[index:index + 2]
        for run in runs
        for index in range(len(run) - 1)
    } - _SEED_STOP_BIGRAMS
    if not grams:
        return 0.0
    return sum(1 for gram in grams if gram in text) / len(grams)


def _chapter_stats(db: Session, story_id: int) -> tuple[list[dict], int, dict[int, str]]:
    """每章 {number, title, chars}、已写章数与章正文纯文本缓存。"""
    rows = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    stats: list[dict] = []
    texts: dict[int, str] = {}
    written = 0
    for c in rows:
        text = _html_to_text(c.novel_content or "").strip()
        chars = count_content_words(c.novel_content)
        stats.append({"number": c.chapter_number, "title": c.title or "", "chars": chars})
        texts[c.chapter_number] = text
        if chars > 0:
            written += 1
    return stats, written, texts


def build_health_report(db: Session, story_id: int) -> dict:
    """全书体检：返回 {foreshadowing, characters, chapters, gaps, summary}。"""
    bp = blueprint_service.get_story_blueprint(db, story_id) or {}
    stats, written, texts = _chapter_stats(db, story_id)
    written_numbers = [s["number"] for s in stats if s["chars"] > 0]
    latest_written_number = max(written_numbers, default=0)

    target_words = (bp.get("spec") or {}).get("target_words")
    if not target_words:
        target_words = story_service.get_bible_word_count(db, story_id)
    target_words = int(target_words or 2000)

    # ── 伏笔 ──
    foreshadowing: list[dict] = []
    for f in bp.get("foreshadowing") or []:
        seed = str(f.get("seed") or "").strip()
        if not seed:
            continue
        setup = f.get("setup_chapter")
        payoff = f.get("payoff_chapter")
        status = str(f.get("status") or "")
        if status == "resolved":
            level, label = "green", "已收"
        elif payoff is not None and int(payoff) <= latest_written_number:
            level, label = "red", f"超期未收（第{payoff}章应回收）"
        elif setup is not None and int(setup) <= latest_written_number:
            coverage = _seed_coverage(seed, texts.get(int(setup), ""))
            percent = round(coverage * 100)
            if coverage >= 0.5:
                level, label = "green", f"已埋未收（第{payoff or '?'}章回收；正文命中 {percent}%）"
            elif coverage >= 0.15:
                level, label = "yellow", f"计划第{setup}章埋，正文仅部分命中（{percent}%）"
            else:
                level, label = "yellow", f"计划第{setup}章埋，正文未检出（{percent}%）"
        else:
            level, label = "blue", f"未埋（计划第{setup or '?'}章埋）"
        foreshadowing.append({
            "seed": seed[:80],
            "setup": setup,
            "payoff": payoff,
            "level": level,
            "label": label,
        })

    # ── 角色消失：蓝图人物名 × 章节正文文本匹配最近出场 ──
    characters: list[dict] = []
    names = [
        str(c.get("name") or "").strip()
        for c in (bp.get("characters_state") or [])
        if str(c.get("name") or "").strip()
    ]
    for name in names:
        last = 0
        for s in stats:
            if s["chars"] > 0 and name in texts.get(s["number"], ""):
                last = s["number"]
        # “未出场 N 章”只数实际已写的章节；编号缺口另在 gaps 分区报告。
        gap = sum(number > last for number in written_numbers)
        if last == 0 and written > 0:
            # 计划里的人物在已写章节里一次都没出现：不能算绿；写了十章以上直接红。
            level = "red" if written >= 10 else "yellow"
            label = f"尚未出场（已写 {written} 章）"
        elif gap >= 20:
            level, label = "red", f"已消失 {gap} 章未出场"
        elif gap >= 10:
            level, label = "yellow", f"{gap} 章未出场"
        else:
            level, label = "green", f"最近第{last}章出场"
        characters.append({"name": name, "last_chapter": last, "gap": gap, "level": level, "label": label})

    # ── 字数异常 ──
    chapters: list[dict] = []
    for s in stats:
        if s["chars"] <= 0:
            continue
        if s["chars"] < target_words * 0.5:
            chapters.append({
                "number": s["number"], "title": s["title"], "chars": s["chars"],
                "target": target_words, "level": "yellow",
                "label": f"字数 {s['chars']} 低于目标 50%（{target_words}）",
            })
        elif s["chars"] > target_words * 2:
            chapters.append({
                "number": s["number"], "title": s["title"], "chars": s["chars"],
                "target": target_words, "level": "red",
                "label": f"字数 {s['chars']} 超过目标 200%（{target_words}）",
            })

    # ── 章节缺口 ──
    numbers = {s["number"] for s in stats}
    gaps: list[int] = []
    if numbers:
        for n in range(1, max(numbers) + 1):
            if n not in numbers:
                gaps.append(n)

    # ── 汇总 ──
    levels = (
        [i["level"] for i in foreshadowing]
        + [i["level"] for i in characters]
        + [i["level"] for i in chapters]
        + (["red"] * len(gaps) if gaps else [])
    )
    summary = {
        "red": sum(1 for lv in levels if lv == "red"),
        "yellow": sum(1 for lv in levels if lv == "yellow"),
        "green": sum(1 for lv in levels if lv == "green"),
        "total": len(levels),
        "written": written,
        "target_words": target_words,
    }
    return {
        "foreshadowing": foreshadowing,
        "characters": characters,
        "chapters": chapters,
        "gaps": gaps,
        "summary": summary,
    }
