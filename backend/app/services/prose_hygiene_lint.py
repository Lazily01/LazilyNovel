"""零 LLM 跨章表达去重与活人感扫描器（纯标准库，不做全局数值配额打分）。

设计原则：
- 不给文学性或比喻设硬上限，而是抓「偷懒复用」：
  1. 跨章重复比喻/意象（基于汉字二元组相似度，识别换词序复读如「硬币掉进深井」↔「落进深井里的一枚硬币」）；
  2. 负向平行句式（「不是 X，是 Y」/「并非……而是……」）：本章第 1 次放过，第 2 次起才提醒；
  3. 高频动作/神态口癖（跨章重复或单章扎堆 ≥3 次）；
  4. 与上一章雷同的收尾动作/意象备忘。
- 所有 finding 的 quote 均保证在待审正文中逐字存在，便于编辑器精准定位与外科手术式单段 Diff。
"""
from __future__ import annotations

import re
import uuid
from typing import Any

# 常见中文小说动作/神态套话（用于提醒扎堆或跨章复读，非硬禁用）
_TIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("顿了顿", re.compile(r"顿了顿")),
    ("停了一瞬", re.compile(r"停了一瞬")),
    ("沉默了片刻/很久", re.compile(r"沉默了(?:片刻|两秒|三秒|一会[儿]?|很久|半晌)")),
    ("指节/指尖发白", re.compile(r"指(?:节|尖)(?:微微)?发白")),
    ("瞳孔收缩", re.compile(r"瞳孔(?:微微)?(?:一缩|缩了一下)")),
    ("深吸一口气", re.compile(r"深吸(?:了)?一口气")),
    ("扯了扯嘴角", re.compile(r"扯(?:了|下|了一下)嘴角")),
    ("脸色铁青", re.compile(r"脸色铁青")),
    ("胸口剧烈起伏", re.compile(r"胸口剧烈起伏")),
    ("声音比预想更稳/低", re.compile(r"声音比预想(?:中)?(?:更|要)?(?:稳|低|平|冷|沙)")),
    ("喉咙发紧", re.compile(r"喉咙(?:有些|微微|一阵)?发紧")),
    ("指尖敲/按桌面", re.compile(r"指尖(?:轻轻)?(?:敲|按|敲了敲|按在)(?:了)?(?:两下|桌面|抽屉|膝盖)")),
    ("心脏/脉搏收紧", re.compile(r"心脏(?:被什么东西)?(?:攥住|收缩|猛地一缩)")),
)

# 负向平行句式（「不是 X，是 Y」/「并非 X，而是 Y」）
_NEG_PARALLEL_RE = re.compile(
    r"(?:不是|并非)[^。！？!?\n“”]{1,18}[。，,；;]\s*(?:而是|是)[^。！？!?\n“”]{1,22}[。！？!?]?"
)

# 明喻片段抽取（兼容 如同/宛若/恰似/……般 以及 2~20 字比喻，过滤「像我」「像你」「像是很…」等泛推断）
_SIMILE_RE = re.compile(
    r"(?:像(?!是(?:很|在|要|说|什么|有|被|没|不))|仿佛|宛如|宛若|犹如|如同|好似|恰似)([^，。！？；：、\n“”\"']{2,20})"
    r"|([\u4e00-\u9fff]{2,8}般)"
)

# 三连以上同构排比（如「同一家人，同一扇门，同一个下午」「没有声音，没有光，没有回答」）
_PARALLEL_TRIPLET_RE = re.compile(
    r"([\u4e00-\u9fff]{2})[^，,。！？；\n“”]{1,14}[，,；;]\s*\1[^，,。！？；\n“”]{1,14}[，,；;]\s*\1[^，,。！？；\n“”]{1,14}[。！？!?]?"
)
_ORDINAL_TRIPLET_RE = re.compile(
    r"第一[^，,。！？；\n“”]{1,16}[，,；;]\s*第二[^，,。！？；\n“”]{1,16}[，,；;]\s*第三[^，,。！？；\n“”]{1,16}[。！？!?]?"
)

# 停用虚词：提升跨章比喻重排检测的信噪比
_STOP_CHARS = frozenset("的一了是在有和与就都而及着把被让给向从到上下来去个只这那她他它我你很更又也才却像仿佛宛如犹如好似里中什么没不能过样边头说做")

# 收尾常见静默/凝视/伤疤发烫/灯灭独处模板标记
_CLOSING_MARKERS: tuple[str, ...] = (
    "沉默", "很久", "盯着", "看着", "指尖", "抽屉", "门把手", "窗外", "暮色", "夜色", "背影",
    "停了一瞬", "没有说话", "没回头", "发烫", "灼痛", "熄灭", "吞没", "暗下来", "影子",
    "一个人", "还没完",
)
_STRONG_CLOSING_CLICHES: tuple[str, ...] = ("发烫", "灼痛", "熄灭", "吞没", "还没完")


def _content_bigrams(text: str) -> set[str]:
    chars = [ch for ch in text if "\u4e00" <= ch <= "\u9fff" and ch not in _STOP_CHARS]
    if len(chars) < 2:
        return set(chars)
    return {chars[i] + chars[i + 1] for i in range(len(chars) - 1)}


def _extract_similes(text: str) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    for m in _SIMILE_RE.finditer(text or ""):
        core = (m.group(1) or m.group(2) or "").strip()
        if core in ("一般", "这般", "那般", "百般", "万般"):
            continue
        content_len = len([c for c in core if "\u4e00" <= c <= "\u9fff" and c not in _STOP_CHARS])
        if content_len < 2:
            continue
        out.append((m.group(0), m.start(), m.end()))
    return out


def _extract_simile_phrases_for_memo(text: str) -> list[str]:
    seen: list[str] = []
    seen_bg: list[set[str]] = []
    for phrase, _, _ in _extract_similes(text):
        bg = _content_bigrams(phrase)
        if len(bg) < 2:
            continue
        if any(_overlap_ratio(bg, prev) >= 0.55 for prev in seen_bg):
            continue
        seen.append(phrase)
        seen_bg.append(bg)
    return seen


def _overlap_ratio(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    common = len(a & b)
    if common < 2:
        return 0.0
    return common / min(len(a), len(b))


def _sentence_around(text: str, start: int, end: int) -> str:
    """扩展为正文内逐字存在的完整短句，方便阅读与局部替换。"""
    left = max(0, max(text.rfind(sep, 0, start) for sep in ("。", "！", "？", "\n")))
    if left > 0 or (text and text[0] in ("。", "！", "？", "\n")):
        left += 1
    while left < start and text[left] in "”」’\"' \t":
        left += 1
    candidates = [pos for sep in ("。", "！", "？", "\n") if (pos := text.find(sep, end)) != -1]
    right = min(candidates) + 1 if candidates else len(text)
    snippet = text[left:right].strip()
    if snippet and text.find(snippet) != -1 and len(snippet) <= 120:
        return snippet
    return text[start:end].strip()


def _closing_excerpt(text: str) -> tuple[str, list[str]]:
    tail = (text or "").strip()[-240:]
    if not tail:
        return "", []
    hits = [m for m in _CLOSING_MARKERS if m in tail]
    return tail, hits


# 词频仅用于提醒。模式归一折叠「转了转左手腕 / 转手腕」等字面变体。
_HABITS = {
    **{term: re.compile(term) for term in (
        "慢悠悠", "慢吞吞", "下意识", "不动声色", "目光", "视线", "指尖", "太阳穴", "手腕", "喉结",
    )},
    "没接话": re.compile(r"没接(?:话|茬|口|下去)"),
    "转手腕": re.compile(r"转(?:了)?(?:转|下|一下)?(?:自己(?:的)?)?[左右]?手腕"),
    "指尖敲击": re.compile(r"(?:指尖.{0,5}?(?:敲|叩)|敲(?:了)?(?:敲|下)?指尖)"),
    "慢悠悠开口": re.compile(r"慢(?:悠悠|吞吞)(?:地)?(?:开口|说|问|道|应声)"),
    "抬眼看": re.compile(r"抬(?:了抬)?眼(?:睛)?(?:望|看)"),
}
_SUBJECT_ACTION = re.compile(r"(他|她|我)(?:又|也|便|才|却|只是)?(抿嘴|摇头|点头|低头|抬手|皱眉|偏头|笑了笑|扯了扯嘴角|没接话)")


def recurring_phrases(texts: list[str], names: list[str] | None = None) -> list[dict]:
    """仅报告至少跨两章的高密度表达，保留最后命中在末章的精确位置。"""
    window = texts[-4:]
    if len(window) < 2:
        return []
    size = sum(len(re.sub(r"\s+", "", t)) for t in window)
    hits: dict[str, list[tuple[int, int, int]]] = {}
    subjects = [re.escape(n) for n in (names or [])[:25] if 2 <= len(n) <= 20]
    pattern = _SUBJECT_ACTION
    if subjects:
        pattern = re.compile(pattern.pattern.replace("(他|她|我)", "(他|她|我|" + "|".join(subjects) + ")"))
    for chapter, body in enumerate(window):
        for label, regex in _HABITS.items():
            for match in regex.finditer(body):
                hits.setdefault(label, []).append((chapter, *match.span()))
        for match in pattern.finditer(body):
            hits.setdefault(match[1] + match[2], []).append((chapter, *match.span()))
    out = []
    for label, spans in hits.items():
        density = len(spans) * 1000 / max(1, size)
        combo = label not in _HABITS or label != _HABITS[label].pattern
        if len(spans) < (3 if combo else 5) or density < (.4 if combo else 1.1) or spans[0][0] == spans[-1][0]:
            continue
        idx, start, end = spans[-1]
        out.append({"term": label, "count": len(spans), "per_thousand": round(density, 2),
                    "quote": _sentence_around(window[idx], start, end), "last": idx})
    return sorted(out, key=lambda x: -x["count"])


def build_prewrite_freshness_memo(prev_texts: list[str], chapter_number: int, names: list[str] | None = None) -> str:
    """生成 2~4 行写前去重备忘（仅在前文确实存在高频/重复表达时返回非空）。"""
    if chapter_number <= 1 or not prev_texts:
        return ""
    valid = [t.strip() for t in prev_texts if (t or "").strip()]
    if not valid:
        return ""

    lines: list[str] = []

    frequent = recurring_phrases(valid[-3:], names=names)
    if frequent:
        lines.append("近章常用表达，可删去重复动作或改用具体行动：" + "、".join(x["term"] for x in frequent[:5]))

    # 1. 前文已用比喻（优先挑最近两章最显眼的 4~6 个）
    recent_similes: list[str] = []
    recent_bgs: list[set[str]] = []
    for txt in reversed(valid[-2:]):
        for phrase in _extract_simile_phrases_for_memo(txt):
            bg = _content_bigrams(phrase)
            if any(_overlap_ratio(bg, prev) >= 0.55 for prev in recent_bgs):
                continue
            recent_similes.append(phrase)
            recent_bgs.append(bg)
            if len(recent_similes) >= 6:
                break
        if len(recent_similes) >= 6:
            break
    if recent_similes:
        lines.append("前文已用过的比喻意象（本章换新，勿原样或倒装复用）：" + "、".join(f"「{s}」" for s in recent_similes))

    # 2. 前文跨章高频动作口癖
    tic_totals: dict[str, int] = {}
    for label, pat in _TIC_PATTERNS:
        cnt = sum(len(pat.findall(t)) for t in valid[-3:])
        if cnt >= 2:
            tic_totals[label] = cnt
    if tic_totals:
        top_tics = sorted(tic_totals.items(), key=lambda kv: kv[1], reverse=True)[:5]
        lines.append("前文高频神态/动作套话（克制复用，改写具体行动）：" + "、".join(f"{k}({v}次)" for k, v in top_tics))

    # 3. 上一章收尾动作/画面（防止章章停在“盯着门沉默很久”或“伤疤发烫+灯灭独处”）
    _, closing_hits = _closing_excerpt(valid[-1])
    if len(closing_hits) >= 2 or any(m in closing_hits for m in _STRONG_CLOSING_CLICHES):
        lines.append(
            "上一章收尾已落点在「" + "/".join(closing_hits[:4]) + "」式画面，本章结尾请换一种落点（如新动作、冲突截断、外部声响或一句关键对话）。"
        )

    return "\n".join(f"- {ln}" for ln in lines)


def scan_prose_slop(
    body: str,
    prev_texts: list[str] | None = None,
    names: list[str] | None = None,
    avoid_terms: list[str] | None = None,
) -> dict[str, Any]:
    """扫描当前正文的套话/跨章复读/负向平行连发，返回可定位的局部微修建议。"""
    text = (body or "").strip()
    if not text:
        return {"findings": [], "summary": "正文为空"}

    prev_valid = [t.strip() for t in (prev_texts or []) if (t or "").strip()]
    prev_similes: list[tuple[str, set[str]]] = []
    for ptxt in prev_valid[-3:]:
        for phrase in _extract_simile_phrases_for_memo(ptxt):
            bg = _content_bigrams(phrase)
            if len(bg) >= 2:
                prev_similes.append((phrase, bg))

    findings: list[dict[str, Any]] = []
    seen_quotes: set[tuple[str, str]] = set()

    def _add(category: str, severity: str, title: str, quote: str, reason: str, count: int = 1) -> None:
        q = (quote or "").strip()
        if not q or (category, q) in seen_quotes or text.find(q) == -1:
            return
        seen_quotes.add((category, q))
        findings.append({
            "id": f"pl-{len(findings) + 1}-{uuid.uuid4().hex[:6]}",
            "category": category,
            "severity": severity,
            "title": title,
            "quote": q,
            "reason": reason,
            "count": count,
        })

    # 1. 跨章重复比喻（如 Ch1「像一枚硬币掉进深井」↔ Ch2「像落进深井里的一枚硬币」）
    cur_similes = _extract_similes(text)
    for phrase, start, end in cur_similes:
        bg = _content_bigrams(phrase)
        if len(bg) < 2:
            continue
        matched_prev = next((p_str for p_str, p_bg in prev_similes if _overlap_ratio(bg, p_bg) >= 0.50), None)
        if matched_prev:
            _add(
                "repeat_simile",
                "warning",
                "跨章复用比喻",
                _sentence_around(text, start, end),
                f"与前文已用比喻「{matched_prev}」高度相似，建议换成新画面或直接白描。",
            )

    # 2. 章内明喻过于密集提醒（与注释一致：≥4 处即提示后几处，鼓励直白白描）
    if len(cur_similes) >= 4:
        for phrase, start, end in cur_similes[3:7]:
            _add(
                "simile_density",
                "info",
                "明喻偏密",
                _sentence_around(text, start, end),
                f"本章已出现 {len(cur_similes)} 处“像/仿佛/如同/……般”比喻，可将此处改为直接动作或感官白描，减少文艺腔。",
                count=len(cur_similes),
            )

    # 3. 负向平行句式（「不是 X，是 Y」）：第 1 次放过，第 2 次起提醒
    neg_hits = list(_NEG_PARALLEL_RE.finditer(text))
    if len(neg_hits) >= 2:
        for m in neg_hits[1:4]:
            _add(
                "neg_parallel",
                "warning",
                "“不是…是…”连发",
                _sentence_around(text, m.start(), m.end()),
                f"本章已出现 {len(neg_hits)} 次「不是/并非…而是/是…」结构（第 1 次保留），建议此处改成直述或动作。",
                count=len(neg_hits),
            )

    # 4. 高频动作/神态口癖（单章 ≥3 次，或与前文累计 ≥4 次）
    for label, pat in _TIC_PATTERNS:
        cur_hits = list(pat.finditer(text))
        if not cur_hits:
            continue
        prev_cnt = sum(len(pat.findall(pt)) for pt in prev_valid[-3:])
        if len(cur_hits) >= 3 or (len(cur_hits) >= 2 and prev_cnt >= 2):
            m = cur_hits[-1]
            _add(
                "tic_repeat",
                "info",
                f"动作口癖重复：{label}",
                _sentence_around(text, m.start(), m.end()),
                f"本章出现 {len(cur_hits)} 次（前文近 3 章 {prev_cnt} 次），建议换一个具体且带人物性格的动作。",
                count=len(cur_hits),
            )

    window = [*prev_valid[-3:], text]
    for hit in recurring_phrases(window, names)[:4]:
        if hit["last"] == len(window) - 1:
            _add("tic_repeat", "info", f"跨章高频 · {hit['term']}", hit["quote"],
                 f"近 {len(window)} 章出现 {hit['count']} 次，可省略重复动作。", hit["count"])

    # 5. 收尾雷同检测
    if prev_valid:
        _, prev_close = _closing_excerpt(prev_valid[-1])
        cur_tail, cur_close = _closing_excerpt(text)
        overlap = [m for m in cur_close if m in prev_close]
        if len(overlap) >= 3 and cur_tail:
            # 取最后一句完整原句作为 quote
            last_para = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()][-1]
            _add(
                "closing_echo",
                "info",
                "章末收尾意象雷同",
                last_para[:120] if text.find(last_para[:120]) != -1 else cur_tail[-80:],
                f"与上一章收尾同时复用「{'、'.join(overlap[:4])}」，可尝试改用新动作、对话截断或具体变故收尾。",
            )

    # 6. 结构排比与短促单句连排（零 LLM，复用原文精确引用）
    for pat, label in (
        (_PARALLEL_TRIPLET_RE, "三连同构排比"),
        (_ORDINAL_TRIPLET_RE, "第一/第二/第三三连排比"),
    ):
        for m in list(pat.finditer(text))[:2]:
            _add(
                "parallel_triplet",
                "info",
                label,
                m.group(0),
                "连续三项同构表达偏模板感，建议保留两项或打散第三项说法。",
            )

    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    run: list[str] = []
    for p in paras:
        plain_len = len(re.sub(r"[^\u4e00-\u9fff]", "", p))
        is_short_punch = (
            1 <= plain_len <= 14
            and not any(q in p for q in ("“", "”", '"', "「", "」", "？", "?"))
            and p.count("。") <= 1
        )
        if is_short_punch:
            run.append(p)
        else:
            if len(run) >= 4:
                snippet = run[0]
                _add(
                    "short_punch_run",
                    "info",
                    "短促单句连排",
                    snippet,
                    f"从此处起连续 {len(run)} 段都是极短单句，检查是否在排队喊结论；可合并两句或插具体动作。",
                    count=len(run),
                )
            run = []
    if len(run) >= 4:
        _add(
            "short_punch_run",
            "info",
            "短促单句连排",
            run[0],
            f"从此处起连续 {len(run)} 段都是极短单句，检查是否在排队喊结论；可合并两句或插具体动作。",
            count=len(run),
        )

    # 7. 样章零频套话黑名单命中（novel-refpack 思路：原作者/样章从不用的套话）
    for term in (avoid_terms or [])[:12]:
        t = str(term or "").strip()
        if not t or len(t) < 2:
            continue
        pos = text.find(t)
        if pos != -1:
            cnt = text.count(t)
            _add(
                "avoid_term",
                "info",
                f"样章避用套话：{t}",
                _sentence_around(text, pos, pos + len(t)),
                f"参考样章未出现「{t}」，本章出现了 {cnt} 次，建议改为具体动作或直白表述。",
                count=cnt,
            )

    summary = (
        f"检出 {len(findings)} 处可打磨表达（均保留第 1 次正常修辞，仅标重复与扎堆）"
        if findings
        else "未检出明显跨章复读或高频套话"
    )
    return {
        "findings": findings[:10],
        "summary": summary,
        "simile_count": len(cur_similes),
        "neg_parallel_count": len(neg_hits),
    }
