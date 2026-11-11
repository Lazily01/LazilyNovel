"""唯一质量指标源：基准脚本、生产门禁、评分接口都从这里取数。

口径（v1.1，2026-11-11）：
- 字数：去空白后的字符数（含标点）
- 对话占比：引号内文字（“”、「」、『』、""）/ 全文字数，**不含引号本身**
- 句长：按 。！？!?；;… 切句后的去空白字符数
- 段落：按换行切自然段，忽略空行与 ==== / ---- 分隔线
- 比喻：含“像/仿佛/如同/宛如/好似/犹如”的句子数；排除图像/录像/摄像头等非比喻词
- 身体反应：部位 + 反应词，或固定搭配；不用单字“冷/疼”这类会误报的词
- 模板词 / AI 味词：复用 app.services.deai_rules，与生产校验同一清单

这里同时保留 canonical 键（char_count/dialogue_ratio/avg_sentence_len…）和
legacy 键（word_count/dialogue_pct/avg_sentence/body_feeling…），
后者只供既有规则与测试平滑迁移；新代码一律用 canonical 键。
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from typing import Any, Sequence

from app.services.deai_rules import build_flavor_pattern, build_template_pattern

# ─── 切分 ────────────────────────────────────────────────────
_PARAGRAPH_SPLIT_RE = re.compile(r"\n+")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;…]+|(?<!\d)\.(?!\d)")
_SEPARATOR_RE = re.compile(r"^\s*(?:[=\-_*~]{3,})\s*$")
_MARKDOWN_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s*")
_MARKDOWN_QUOTE_RE = re.compile(r"^\s{0,3}>\s?")

# ─── 对话 ────────────────────────────────────────────────────
# 全角弯引号、直角引号、双直角引号、半角双引号（兼容半角标点稿）
_DIALOGUE_RE = re.compile(r"“([^”]*)”|「([^」]*)」|『([^』]*)』|\"([^\"\n]*)\"")

# ─── 比喻 ────────────────────────────────────────────────────
# 排除“图像/影像/偶像/画像/像素/好像/录像/摄像/塑像/雕像”等非比喻词。
# 不排除“人”：小说里“那人像……”远比“人像（portrait）”常见。
_SIMILE_RE = re.compile(
    r"(?<![图影偶画肖好录素塑佛雕铜石摄])像|仿佛|如同|宛如|好似|犹如"
)

# ─── 身体反应 ────────────────────────────────────────────────
# 部位 + 反应词，或常见固定搭配；比单字词表更少误报。
_BODY_REACTION_RE = re.compile(
    r"(?:心口|胸口|喉咙|喉结|瞳孔|指尖|手心|指节|指关节|后背|后颈|头皮|胃里|太阳穴|膝盖|腿|脸|耳根)"
    r"[^，。！？!?；;\n]{0,6}(?:一紧|一沉|一颤|发紧|发凉|发冷|发烫|发热|发麻|发软|发白|冒汗|出汗|直跳|突突|痉挛|收缩|滚动|滚|僵|颤|抖)"
    r"|心跳[^，。！？!?；;\n]{0,6}|呼吸[^，。！？!?；;\n]{0,4}(?:滞|窒|乱|急|重)|"
    r"倒吸一口凉气|倒抽一口凉气|倒吸凉气|浑身一颤|打了个哆嗦|打了个寒颤|"
    r"咬紧牙关|咬住下唇|咬唇|指甲掐进|冷汗|冒冷汗|喘不过气|喘不上气"
)

# ─── 其他体征 ────────────────────────────────────────────────
_TIME_QUANTIFIER_RE = re.compile(
    r"(?:[0-9]+|[一二两三四五六七八九十百千万]+)\s*"
    r"(?:分钟|小时|时辰|个月|秒钟|秒|天|日|周|月|年|遍|次|回|步|口)"
)
_CONFLICT_RE = re.compile(
    r"吵|骂|吼|喊|摔|砸|抢|夺|逼|质问|呵斥|冷笑|嘲笑|讥讽|拒绝|威胁|争执|争吵|动手|"
    r"巴掌|耳光|滚出去|闭嘴|凭什么|轮不到|少管|别管|不行|不准|不许|找死|脸色铁青|拍桌|瞪着|瞪了"
)
_ACTION_RE = re.compile(
    r"走|跑|站|坐|躺|靠|推|拉|关门|关上|关掉|开门|开口|打开|推开|拉开|掀开|拿|放|转|抬|"
    r"点头|摇头|笑|叹|伸|握|捏|塞|扔|踢|踩|停|看|盯|望|吃|喝|洗|擦|穿|脱|爬|跳|冲|追|逃|躲|"
    r"抱|拍|敲|倒|递|接|夹|拧|按|摸|拽|扯|扑|跪|蹲|回头|转身|低头|抬头|起身"
)
_ENDS_WITH_DIALOGUE_RE = re.compile(r"[」”』\"]\s*[。！？!?…]*\s*$")

_TEMPLATE_PATTERN = build_template_pattern()
_FLAVOR_PATTERN = build_flavor_pattern()
# 公开别名：门禁/验收等外部模块直接复用同一份清单。
TEMPLATE_PATTERN = _TEMPLATE_PATTERN
FLAVOR_PATTERN = _FLAVOR_PATTERN

# ─── 生产门禁仍在用的 legacy 体征 ─────────────────────────────
PERC_PATTERN = re.compile(
    r"听见|听得|闻到|闻见|看清|觉着|觉得|心里|心口|胸口|胃里|嗓子眼|"
    r"后脖|后背|手心|眼前|鼻子里|才明白|明白过来|回过神|忽然想起|"
    r"想起|盘算|算了算|怕的是"
)
ANON_PATTERN = re.compile(r"有人小声|有人嘀咕|众人|旁边有人|人群里有人|不知谁|有人低声")
NOT_IS_PATTERN = re.compile(r"不是[^。！？\n]{1,20}[，]?是")
EVEN_PATTERN = re.compile(r"连[^。！？\n]{1,15}[都也]")
NO_NO_PATTERN = re.compile(r"没有[^。！？\n]{1,15}[，,]?没有")
SILENCE_PATTERN = re.compile(r"没说话|沉默了|没有表情|没有回答|没吭声|不吭声")
ENUM_PATTERN = re.compile(r"[^。！？\n]+、[^。！？\n]+、[^。！？\n]+")
POSTURE_PATTERN = re.compile(r"你自己想|你会知道的|到时候你就明白|我不解释")
MARKDOWN_PATTERN = re.compile(r"^\s*[>*|+-]\s|`|\*\*", re.MULTILINE)
THAT_START_PATTERN = re.compile(r"^那[^。！？\n]{0,6}", re.MULTILINE)
THESIS_ENDING_PATTERN = re.compile(
    r"他终于(明白|懂得|知道|想通)|她终于(明白|懂得|知道|想通)|"
    r"这就是(生活|人生|命运|爱情)|一切都会过去|都会好起来|"
    r"学会了(放下|接受|原谅)|终于(释然|放下)|原来(爱|人生|命运|时间)才是"
)


def _compact(text: str) -> str:
    """去掉全部空白，作为字数/长度口径。"""
    return re.sub(r"\s+", "", text)


def _clean_markdown(text: str) -> str:
    """去掉会污染统计的 Markdown 标记（标题井号、引用号、粗体、代码围栏）。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    in_fence = False
    for raw in normalized.split("\n"):
        line = raw.rstrip()
        if _MARKDOWN_FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line = _MARKDOWN_HEADING_RE.sub("", line)
        line = _MARKDOWN_QUOTE_RE.sub("", line)
        line = line.replace("**", "").replace("__", "")
        lines.append(line)
    return "\n".join(lines)


def split_paragraphs(text: str) -> list[str]:
    """按换行切自然段；忽略空行与 ==== / ---- 之类的分隔线。"""
    paragraphs: list[str] = []
    for block in _PARAGRAPH_SPLIT_RE.split(text):
        para = block.strip()
        if not para or _SEPARATOR_RE.match(para):
            continue
        paragraphs.append(para)
    return paragraphs


def split_sentences(text: str) -> list[str]:
    """按中英文句末标点切句；段落内无句末标点则整段算一句。"""
    sentences: list[str] = []
    for para in split_paragraphs(text):
        start = 0
        for match in _SENTENCE_SPLIT_RE.finditer(para):
            chunk = para[start:match.start()].strip()
            if chunk:
                sentences.append(chunk)
            start = match.end()
        tail = para[start:].strip()
        if tail:
            sentences.append(tail)
    return sentences


def extract_dialogue_spans(text: str) -> list[str]:
    """提取所有引号内的对话文本（不含引号本身）。"""
    spans: list[str] = []
    for match in _DIALOGUE_RE.finditer(text):
        spans.append(next((group for group in match.groups() if group is not None), ""))
    return spans


def strip_dialogue(text: str) -> str:
    """去掉引号对话，留下叙述层，用于模板词的对话豁免统计。"""
    return _DIALOGUE_RE.sub("", text)


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: Sequence[float]) -> float:
    """总体标准差（单元素/空序列返回 0，避免 statistics.stdev 抛错）。"""
    return statistics.pstdev(values) if len(values) >= 1 else 0.0


def _per_1000(count: int, char_count: int) -> float:
    return round(count / max(char_count / 1000, 1), 2)


def hero_repeat_clusters(lines: list[str], hero: str) -> int:
    """主角名连用簇数：连续 3 句内主角名出现≥2 次计一个簇。"""
    if not hero or len(lines) < 3:
        return 0
    clusters = 0
    i = 0
    while i <= len(lines) - 3:
        if sum(hero in lines[i + j] for j in range(3)) >= 2:
            clusters += 1
            i += 3
        else:
            i += 1
    return clusters


def analyze_text(text: str, hero: str = "") -> dict[str, Any]:
    """对一段章节文本计算全部指标（纯函数，无外部依赖）。"""
    raw = text or ""
    cleaned = _clean_markdown(raw)
    paragraphs = split_paragraphs(cleaned)
    sentences = split_sentences(cleaned)
    compact = _compact(cleaned)
    char_count = len(compact)

    paragraph_lens = [len(_compact(p)) for p in paragraphs]
    sentence_lens = [len(_compact(s)) for s in sentences if _compact(s)]

    dialogue_spans = extract_dialogue_spans(cleaned)
    dialogue_chars = sum(len(_compact(span)) for span in dialogue_spans)
    dialogue_paragraphs = sum(1 for p in paragraphs if _DIALOGUE_RE.search(p))

    template_count = len(_TEMPLATE_PATTERN.findall(cleaned))
    template_narration_count = len(_TEMPLATE_PATTERN.findall(strip_dialogue(cleaned)))
    flavor_count = len(_FLAVOR_PATTERN.findall(cleaned))

    simile_sentence_count = sum(1 for s in sentences if _SIMILE_RE.search(s))
    body_reaction_count = len(_BODY_REACTION_RE.findall(cleaned))

    time_units = [_compact(m) for m in _TIME_QUANTIFIER_RE.findall(cleaned)]
    repeated_times = {unit: count for unit, count in Counter(time_units).items() if count >= 2}

    duplicate_paragraphs = 0
    seen: set[str] = set()
    for para in paragraphs:
        key = _compact(para)
        if len(key) <= 6:
            continue
        if key in seen:
            duplicate_paragraphs += 1
        else:
            seen.add(key)

    head = compact[:200]
    tail = compact[-200:]
    opening_dialogue = bool(_DIALOGUE_RE.search(head))
    opening_conflict = bool(_CONFLICT_RE.search(head))
    if opening_dialogue and opening_conflict:
        opening_type = "dialogue+conflict"
    elif opening_dialogue:
        opening_type = "dialogue"
    elif opening_conflict:
        opening_type = "conflict"
    else:
        opening_type = "plain"

    last_sentence = split_sentences(tail)[-1] if tail else ""
    ending_dialogue = bool(_ENDS_WITH_DIALOGUE_RE.search(tail))
    ending_action = bool(_ACTION_RE.search(strip_dialogue(last_sentence)))
    if ending_dialogue and ending_action:
        ending_type = "dialogue+action"
    elif ending_dialogue:
        ending_type = "dialogue"
    elif ending_action:
        ending_type = "action"
    else:
        ending_type = "plain"

    perception = len(PERC_PATTERN.findall(cleaned))
    base = max(char_count, 1)
    return {
        # canonical
        "char_count": char_count,
        "sentence_count": len(sentences),
        "paragraph_count": len(paragraphs),
        "dialogue_chars": dialogue_chars,
        "dialogue_ratio": round(dialogue_chars / base, 3),
        "dialogue_paragraph_ratio": round(dialogue_paragraphs / len(paragraphs), 3) if paragraphs else 0.0,
        "avg_sentence_len": round(_mean(sentence_lens), 2),
        "sentence_len_std": round(_std(sentence_lens), 2),
        "paragraph_len_median": round(float(statistics.median(paragraph_lens)), 1) if paragraph_lens else 0.0,
        "paragraph_median": round(float(statistics.median(paragraph_lens)), 1) if paragraph_lens else 0.0,
        "paragraph_len_max": max(paragraph_lens) if paragraph_lens else 0,
        "paragraph_len_std": round(_std(paragraph_lens), 2),
        "short_para_ratio": round(
            sum(1 for length in paragraph_lens if length <= 20) / max(len(paragraph_lens), 1), 3
        ),
        "template_count": template_count,
        "template_narration_count": template_narration_count,
        "template_per_500": round(template_count * 500 / base, 2),
        "flavor_count": flavor_count,
        "flavor_per_500": round(flavor_count * 500 / base, 2),
        "simile_sentence_count": simile_sentence_count,
        "simile_per_1000": _per_1000(simile_sentence_count, char_count),
        "body_reaction_count": body_reaction_count,
        "body_reaction_per_500": round(body_reaction_count * 500 / base, 2),
        "body_per_1000": _per_1000(body_reaction_count, char_count),
        "repeated_time_quantifiers": repeated_times,
        "repeated_time_count": len(repeated_times),
        "duplicate_paragraph_count": duplicate_paragraphs,
        "dash_count": cleaned.count("——"),
        "opening_dialogue": opening_dialogue,
        "opening_conflict": opening_conflict,
        "opening_type": opening_type,
        "opening_hook": opening_dialogue or opening_conflict,
        "ending_dialogue": ending_dialogue,
        "ending_action": ending_action,
        "ending_type": ending_type,
        "ending_hook": ending_dialogue or ending_action,
        # legacy aliases（生产门禁/旧测试仍读这些键）
        "word_count": char_count,
        "dialogue_pct": round(dialogue_chars / base * 100, 1),
        "perception": perception,
        "per_500": round(perception * 500 / base, 1),
        "body_feeling": body_reaction_count,
        "anonymous_feedback": len(ANON_PATTERN.findall(cleaned)),
        "dash": cleaned.count("——"),
        "not_is": len(NOT_IS_PATTERN.findall(cleaned)),
        "even": len(EVEN_PATTERN.findall(cleaned)),
        "no_a_no_b": len(NO_NO_PATTERN.findall(cleaned)),
        "hero_repeat": hero_repeat_clusters(paragraphs, hero),
        "silence": len(SILENCE_PATTERN.findall(cleaned)),
        "simile": simile_sentence_count,
        "triple_enum": len(ENUM_PATTERN.findall(cleaned)),
        "template_phrase": template_count,
        "flavor": flavor_count,
        "that_start": len(THAT_START_PATTERN.findall(cleaned)),
        "thesis_tail": len(THESIS_ENDING_PATTERN.findall(cleaned[-400:])),
        "posture": len(POSTURE_PATTERN.findall(cleaned)),
        "markdown": len(MARKDOWN_PATTERN.findall(raw)),
        "avg_sentence": round(_mean(sentence_lens), 1),
        "longest_sentence": max(sentence_lens) if sentence_lens else 0,
        "avg_paragraph": round(_mean(paragraph_lens), 1),
        "longest_paragraph": max(paragraph_lens) if paragraph_lens else 0,
        "repeated_units": sorted(repeated_times),
    }


def evaluate_flags(metrics: dict[str, Any]) -> list[str]:
    """把明显偏离健康区间的指标翻译成提示码（参考，不做合格判定）。"""
    if metrics["char_count"] == 0:
        return ["empty_text"]
    flags: list[str] = []
    if metrics["dialogue_ratio"] < 0.15:
        flags.append("dialogue_low")
    elif metrics["dialogue_ratio"] > 0.70:
        flags.append("dialogue_high")
    if metrics["template_count"] > 0:
        flags.append("template_phrase")
    if metrics["template_per_500"] > 1:
        flags.append("template_dense")
    if metrics["flavor_per_500"] > 1:
        flags.append("flavor_dense")
    if metrics["duplicate_paragraph_count"] >= 2:
        flags.append("duplicate_paragraphs")
    if not metrics["opening_hook"]:
        flags.append("opening_plain")
    if not metrics["ending_hook"]:
        flags.append("ending_flat")
    return flags
