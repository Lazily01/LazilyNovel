"""作品体检报告：全书健康检查（零 LLM）。

伏笔埋收 / 角色消失 / 字数异常 / 章节缺口 —— 全部确定性计算，
红（问题）/ 黄（预警）/ 绿（正常）三色，写作 50 章后作为第一手健康仪表。
"""
from __future__ import annotations

import re

from collections import Counter

from sqlalchemy.orm import Session

from shared.models.chapter import Chapter
from app.services.chapter_status import chapter_statuses, content_status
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


def _excerpt(chapter: dict, text: str, key: str = "", times: int = 0) -> dict:
    """只传命中处附近的原文，不把整章复制到每条检查中。"""
    at = text.find(key)
    start = max(0, at - 100)
    end = at + len(key) + 145
    return {
        "number": chapter["number"], "title": chapter["title"],
        "key": key, "times": times,
        "context": ("…" if start else "") + text[start:end] + ("…" if end < len(text) else ""),
    }


def _seed_key(seed: str, text: str) -> str:
    # 优先长短语，同等长度优先辨识度高的词。仅供定位，不改变埋设判断。
    runs = re.findall(r"[一-鿿]{2,}", seed)
    for size in range(8, 1, -1):
        words = [run[i:i + size] for run in runs for i in range(len(run) - size + 1)]
        hits = [w for w in words if w not in _SEED_STOP_BIGRAMS and w in text]
        if hits:
            return min(hits, key=text.count)
    return ""


def _manual_aliases(db: Session, story_id: int) -> dict[str, list[str]]:
    """按照档案的操作顺序应用手动合并、拆分和改名，不猜测同名人物。"""
    from shared.models.analyzer import AnalyzerEntityOverride as Edit

    mapping = {}
    edits = db.query(Edit).filter(Edit.novel_id == str(story_id), Edit.override_type.in_(
        ("alias_merge", "alias_split", "entity_rename"))).order_by(Edit.created_at, Edit.id)
    for row in edits.all():
        data = row.override_json or {}
        if row.override_type == "alias_merge":
            target = data.get("canonical")
            members = data.get("members") or []
        elif row.override_type == "alias_split":
            target = data.get("to")
            members = data.get("aliases") or []
        else:
            target = data.get("to")
            members = [row.override_key, *(k for k, v in mapping.items() if v == row.override_key)]
        for member in members:
            if target and member != target:
                mapping[member] = target
            else:
                mapping.pop(member, None)
    result = {}
    for alias, target in mapping.items():
        result.setdefault(target, []).append(alias)
    return result


def _character_matches(bp: dict, chapters: list[dict], texts: dict[int, str], manual=None):
    aliases = bp.get("aliases") or {}
    roster = {}
    for c in bp.get("characters_state") or []:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        names = roster.setdefault(name, {name})
        for source in ((manual or {}).get(name), c.get("aliases"), aliases.get(name) if isinstance(aliases, dict) else None):
            if isinstance(source, list):
                names.update(a.strip() for a in source if isinstance(a, str) and a.strip())

    owners = Counter(a for names in roster.values() for a in names)
    for name, names in roster.items():
        terms = [a for a in names if a == name or owners[a] == 1]
        pattern = re.compile("|".join(map(re.escape, sorted(terms, key=lambda a: (-len(a), a)))))

        def matches(regex):
            result = []
            for chapter in chapters:
                text = texts[chapter["number"]]
                first = regex.search(text)
                if first:
                    result.append(_excerpt(chapter, text, first.group(), len(regex.findall(text))))
            return result

        evidence = matches(pattern)
        candidate = ""
        if not evidence and len(name) >= 2:
            options = [name[-3:], name[-2:]] if len(name) >= 4 else []
            if len(name) in (2, 3):
                options += [prefix + name[-1] for prefix in ("小", "阿")]
            for short in options:
                if short == name:
                    continue
                if not re.fullmatch(r"[一-鿿]+", short) or short in _SEED_STOP_BIGRAMS:
                    continue
                if any(short in a for other, terms in roster.items() if other != name for a in terms):
                    continue
                evidence = matches(re.compile(re.escape(short)))
                if evidence:
                    candidate = short
                    break
        yield name, candidate, evidence


def _chapter_stats(db: Session, story_id: int) -> tuple[list[dict], dict[int, str]]:
    rows = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    stats: list[dict] = []
    texts: dict[int, str] = {}
    statuses = chapter_statuses(db, rows)
    for c in rows:
        text = _html_to_text(c.novel_content or "").strip()
        chars = count_content_words(c.novel_content)
        stats.append({"number": c.chapter_number, "title": c.title or "", "chars": chars,
                      "status": statuses[c.chapter_number], "chapter_id": getattr(c, "id", None),
                      "version": getattr(c, "content_version", None)})
        texts[c.chapter_number] = text
    return stats, texts


def build_health_report(db: Session, story_id: int) -> dict:
    """全书体检：返回 {foreshadowing, characters, chapters, gaps, summary}。"""
    bp = blueprint_service.get_story_blueprint(db, story_id) or {}
    stats, texts = _chapter_stats(db, story_id)
    chapters_with_text = [s for s in stats if s["status"] == "written"]
    drafts = [{**s, "evidence": [_excerpt(s, texts[s["number"]])]} for s in stats if s["status"] == "draft"]
    texts = {s["number"]: texts[s["number"]] for s in chapters_with_text}
    written = len(chapters_with_text)
    written_by_number = {s["number"]: s for s in chapters_with_text}
    written_numbers = list(written_by_number)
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
        evidence = []
        for number in dict.fromkeys((setup, payoff)):
            chapter = written_by_number.get(int(number)) if number is not None else None
            if chapter:
                text = texts[chapter["number"]]
                key = _seed_key(seed, text)
                if key:
                    evidence.append(_excerpt(chapter, text, key))
        foreshadowing.append({
            "evidence": evidence,
            "seed": seed[:80],
            "setup": setup,
            "payoff": payoff,
            "level": level,
            "label": label,
        })

    # ── 角色消失：蓝图人物名 × 章节正文文本匹配最近出场 ──
    characters: list[dict] = []
    bible = story_service.get_story_bible(db, story_id) or {}
    introductions = {c.get("name"): int(c["intro_chapter"])
                     for c in [*(bible.get("supporting_cast") or []), *(bp.get("characters_state") or [])]
                     if isinstance(c, dict) and str(c.get("intro_chapter") or "").isdigit()}
    manual = _manual_aliases(db, story_id)
    for name, candidate, evidence in _character_matches(bp, chapters_with_text, texts, manual):
        last = evidence[-1]["number"] if evidence and not candidate else 0
        # “未出场 N 章”只数实际已写的章节；编号缺口另在 gaps 分区报告。
        gap = sum(number > last for number in written_numbers)
        if not last and introductions.get(name, 0) > latest_written_number:
            level, label = "blue", f"计划第{introductions[name]}章出场"
        elif candidate:
            level, label = "yellow", f"可能使用了简称 · {len(evidence)} 章提及"
        elif not written:
            level, label = "blue", "暂无正文可核对"
        elif last == 0:
            # 计划里的人物在已写章节里一次都没出现：不能算绿；写了十章以上直接红。
            level = "red" if written >= 10 else "yellow"
            label = f"尚未出场（已写 {written} 章）"
        elif gap >= 20:
            level, label = "red", f"已消失 {gap} 章未出场"
        elif gap >= 10:
            level, label = "yellow", f"{gap} 章未出场"
        else:
            level, label = "green", f"最近第{last}章出场"
        characters.append({
            "name": name, "last_chapter": last, "gap": gap, "level": level, "label": label,
            "candidate": candidate, "evidence": evidence,
        })

    # ── 字数异常 ──
    chapters: list[dict] = []
    for s in chapters_with_text:
        if content_status(texts[s["number"]]) == "draft":
            chapters.append({**s, "confirmed": True, "evidence": [_excerpt(s, texts[s["number"]])],
                             "target": target_words, "level": "green", "label": "已由作者确认为正文"})
        elif s["chars"] < target_words * 0.5:
            chapters.append({
                "number": s["number"], "title": s["title"], "chars": s["chars"],
                "evidence": [_excerpt(s, texts[s["number"]])],
                "target": target_words, "level": "yellow",
                "label": f"字数 {s['chars']} 低于目标 50%（{target_words}）",
            })
        elif s["chars"] > target_words * 2:
            chapters.append({
                "number": s["number"], "title": s["title"], "chars": s["chars"],
                "evidence": [_excerpt(s, texts[s["number"]])],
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
        "drafts": drafts,
        "gaps": gaps,
        "summary": summary,
    }
