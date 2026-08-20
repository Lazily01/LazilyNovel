"""章节机械质量检查（规则移植自 novel-writer 项目的 check_novel.py）。

确定性、零 LLM 成本：感知密度、身体感官、AI 味模具句、句子长度。
写完章节后由 check_chapter 工具一并运行——AI 味从"感觉"变成"数字"。

格式适配说明：本项目正文为「一句一行」（每句一个 <p>），
原脚本针对"流动段落"的段落节奏规则（单句段数量/连续单句串/开篇段长）
不适用，已去除；保留内容规则与句长规则（每句=一行）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass


PERC_PATTERN = re.compile(
    r"听见|听得|闻到|闻见|看清|觉着|觉得|心里|心口|胸口|胃里|嗓子眼|"
    r"后脖|后背|手心|眼前|鼻子里|才明白|明白过来|回过神|忽然想起|"
    r"想起|盘算|算了算|怕的是"
)
BODY_PATTERN = re.compile(
    r"饿|渴|冷|疼|酸|累|腥|馊|发软|发涩|发凉|发紧|打颤|哆嗦|"
    r"咽了口|口水|抽了一下|喘"
)
ANON_PATTERN = re.compile(
    r"有人小声|有人嘀咕|众人|旁边有人|人群里有人|不知谁|有人低声"
)
NOT_IS_PATTERN = re.compile(r"不是[^。！？\n]{1,20}[，]?是")
EVEN_PATTERN = re.compile(r"连[^。！？\n]{1,15}[都也]")
# 来源：writing-and-revision.md 去AI味——「没有A，没有B」工整模板
NO_NO_PATTERN = re.compile(r"没有[^。！？\n]{1,15}[，,]?没有")
SILENCE_PATTERN = re.compile(r"没说话|沉默了|没有表情|没有回答|没吭声|不吭声")
SIMILE_PATTERN = re.compile(r"像[一二]?[个台块只场道条把]")
ENUM_PATTERN = re.compile(r"[^。！？\n]+、[^。！？\n]+、[^。！？\n]+")
TEMPLATE_PATTERN = re.compile(
    r"眼神冰冷|嘴角勾起|身躯一震|倒吸一口凉气|心中掀起|惊涛骇浪|"
    r"前所未有|一字一顿|全场死寂|落针可闻|杀意弥漫|殊不知|旋即|就在这时"
)
POSTURE_PATTERN = re.compile(r"你自己想|你会知道的|到时候你就明白|我不解释")
MARKDOWN_PATTERN = re.compile(r"^\s*[>*|+-]\s|`|\*\*", re.MULTILINE)
NUMBER_UNIT_PATTERN = re.compile(r"[一二两三四五六七八九十百千]+(?:秒|分钟|时辰|遍|次|步|口)")


@dataclass(frozen=True)
class Rule:
    label: str
    key: str
    op: str
    limit: float | tuple[float, float]


# 适配「一句一行」格式的规则集（去掉段落节奏类，保留内容与句长类）
BASE_RULES = (
    Rule("感知句", "perception", "ge", 12),
    Rule("感知/500字", "per_500", "ge", 2),
    Rule("身体感官", "body_feeling", "ge", 3),
    Rule("无名反馈", "anonymous_feedback", "le", 0),
    Rule("破折号", "dash", "le", 5),
    Rule("三字", "three", "le", 8),
    Rule("不是A是B", "not_is", "le", 1),
    Rule("连…都/也", "even", "le", 1),
    # 来源：writing-and-revision.md 去AI味——工整模板「没有A，没有B」
    Rule("没有A没有B", "no_a_no_b", "le", 1),
    # 来源：人工通读清单「情绪通过重复动作机械表达」的代理指标：
    # 主角名连续 3 句内出现≥2 次的簇全章≤3（动作复用/主语堆叠）
    Rule("主角名连用", "hero_repeat", "le", 3),
    Rule("沉默回应", "silence", "le", 3),
    Rule("比喻像…", "simile", "le", 3),
    Rule("顿号三连", "triple_enum", "le", 1),
    Rule("模板高频词", "template_phrase", "le", 0),
    Rule("装逼不解释", "posture", "le", 0),
    Rule("Markdown残留", "markdown", "le", 0),
    Rule("平均句长", "avg_paragraph", "range", (20, 45)),
    Rule("最长句", "longest_paragraph", "le", 60),
)


def html_to_plain(html: str) -> str:
    """章节 HTML → 纯文本（每 <p> 一行）。"""
    if not html:
        return ""
    text = re.sub(r"</(?:p|div|h[1-6]|li|blockquote)>", "\n", html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _longest_short_run(lengths) -> int:
    current = 0
    longest = 0
    for length in lengths:
        current = current + 1 if length <= 15 else 0
        longest = max(longest, current)
    return longest


def _hero_repeat_clusters(lines: list[str], hero: str) -> int:
    """主角名连用簇数：连续 3 句内主角名出现≥2 次计一个簇（动作复用代理指标）。

    来源：writing-and-revision.md 人工通读清单「情绪是否通过重复动作机械表达」。
    一句一行格式下，连续句都挂主角名做主语 = 机械排比/动作堆叠。
    """
    if not hero or len(lines) < 3:
        return 0
    clusters = 0
    i = 0
    while i <= len(lines) - 3:
        if sum(hero in lines[i + j] for j in range(3)) >= 2:
            clusters += 1
            i += 3  # 跳过该簇，避免重叠计数
        else:
            i += 1
    return clusters


def inspect_text(text: str, hero: str = "") -> dict:
    lines = [part.strip() for part in text.splitlines() if part.strip()]
    lengths = [len(re.sub(r"\s", "", part)) for part in lines]
    compact = re.sub(r"\s", "", text)
    word_count = len(compact)
    perception = len(PERC_PATTERN.findall(text))
    number_units = NUMBER_UNIT_PATTERN.findall(text)
    repeated_units = sorted({item for item in number_units if number_units.count(item) > 1})
    hero_pattern = (
        re.compile(re.escape(hero) + r"[^。！？\n]{0,12}(?:" + PERC_PATTERN.pattern + r")")
        if hero else None
    )
    return {
        "word_count": word_count,
        "perception": perception,
        "hero_perception": len(hero_pattern.findall(text)) if hero_pattern else None,
        "per_500": round(perception / max(word_count / 500, 1), 1),
        "body_feeling": len(BODY_PATTERN.findall(text)),
        "anonymous_feedback": len(ANON_PATTERN.findall(text)),
        "dash": text.count("——"),
        "three": text.count("三"),
        "not_is": len(NOT_IS_PATTERN.findall(text)),
        "even": len(EVEN_PATTERN.findall(text)),
        "no_a_no_b": len(NO_NO_PATTERN.findall(text)),
        "hero_repeat": _hero_repeat_clusters(lines, hero),
        "silence": len(SILENCE_PATTERN.findall(text)),
        "simile": len(SIMILE_PATTERN.findall(text)),
        "triple_enum": len(ENUM_PATTERN.findall(text)),
        "template_phrase": len(TEMPLATE_PATTERN.findall(text)),
        "posture": len(POSTURE_PATTERN.findall(text)),
        "markdown": len(MARKDOWN_PATTERN.findall(text)),
        "avg_paragraph": round(sum(lengths) / len(lengths), 1) if lengths else 0,
        "longest_paragraph": max(lengths) if lengths else 0,
        "repeated_units": repeated_units,
        "opening_800_has_body": bool(BODY_PATTERN.search(compact[:800])),
        "_unused_short_run": _longest_short_run(lengths),
    }


def _rule_passes(value: float, rule: Rule) -> bool:
    if rule.op == "le":
        return value <= float(rule.limit)
    if rule.op == "ge":
        return value >= float(rule.limit)
    low, high = rule.limit
    return low <= value <= high


def _limit_text(rule: Rule) -> str:
    if rule.op == "le":
        return f"≤{rule.limit}"
    if rule.op == "ge":
        return f"≥{rule.limit}"
    low, high = rule.limit
    return f"{low}~{high}"


def check_chapter_quality(html: str, *, hero: str = "", target: int | None = None) -> tuple[dict, list[str]]:
    """机械检查章节质量。返回 (metrics, failures)。failures 为空=全部通过。"""
    text = html_to_plain(html)
    metrics = inspect_text(text, hero)
    failures: list[str] = []
    if target is not None:
        count = int(metrics["word_count"])
        if not target - 200 <= count <= target + 200:
            failures.append(f"字数={count}，要求 {target - 200}~{target + 200}")
    for rule in BASE_RULES:
        value = float(metrics[rule.key])
        if not _rule_passes(value, rule):
            failures.append(f"{rule.label}={metrics[rule.key]}（要求 {_limit_text(rule)}）")
    repeated = metrics["repeated_units"]
    if repeated:
        failures.append(f"重复时间量词={repeated}")
    return metrics, failures
