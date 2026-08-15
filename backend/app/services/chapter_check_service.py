"""章节体检：确定性机械检查（移植自 novel-writer skill 的 check_novel.py）。

输入纯文本（调用方负责剥 HTML），输出指标 + 未通过项 + 可定位的命中片段。
不依赖 LLM，纯正则统计。规则阈值与原脚本一致。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

PERC_PATTERN = re.compile(
    r"听见|听得|闻到|闻见|看清|觉着|觉得|心里|心口|胸口|胃里|嗓子眼|"
    r"后脖|后背|手心|眼前|鼻子里|才明白|明白过来|回过神|忽然想起|"
    r"想起|盘算|算了算|怕的是"
)
BODY_PATTERN = re.compile(
    r"饿|渴|冷|疼|酸|累|腥|馊|发软|发涩|发凉|发紧|打颤|哆嗦|"
    r"咽了口|口水|抽了一下|喘"
)
ANON_PATTERN = re.compile(r"有人小声|有人嘀咕|众人|旁边有人|人群里有人|不知谁|有人低声")
NOT_IS_PATTERN = re.compile(r"不是[^。！？\n]{1,20}[，]?是")
EVEN_PATTERN = re.compile(r"连[^。！？\n]{1,15}[都也]")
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


BASE_RULES = (
    Rule("感知句", "perception", "ge", 12),
    Rule("感知/500字", "per_500", "ge", 2),
    Rule("身体感官", "body_feeling", "ge", 3),
    Rule("无名反馈", "anonymous_feedback", "le", 0),
    Rule("破折号", "dash", "le", 5),
    Rule("三字", "three", "le", 8),
    Rule("不是A是B", "not_is", "le", 1),
    Rule("连…都/也", "even", "le", 1),
    Rule("沉默回应", "silence", "le", 3),
    Rule("比喻像…", "simile", "le", 3),
    Rule("顿号三连", "triple_enum", "le", 1),
    Rule("模板高频词", "template_phrase", "le", 0),
    Rule("装逼不解释", "posture", "le", 0),
    Rule("Markdown残留", "markdown", "le", 0),
    Rule("单句成段", "short_paragraphs", "ge", 8),
    Rule("连续单句串", "max_short_run", "le", 4),
    Rule("平均段长", "avg_paragraph", "range", (25, 35)),
    Rule("连续3段>60", "long_run", "le", 0),
    Rule("开篇3段最长", "opening_max", "le", 45),
    Rule("最长段", "longest_paragraph", "le", 60),
)


def _longest_short_run(lengths: Iterable[int]) -> int:
    current = 0
    longest = 0
    for length in lengths:
        current = current + 1 if length <= 15 else 0
        longest = max(longest, current)
    return longest


def _snippet(text: str, match: re.Match) -> str:
    """命中片段带前后文（用于前端面板展示定位）。"""
    start = max(0, match.start() - 12)
    end = min(len(text), match.end() + 12)
    return text[start:end].replace("\n", " ")


def _rule_passes(value: float, rule: Rule) -> bool:
    if rule.op == "le":
        return value <= float(rule.limit)
    if rule.op == "ge":
        return value >= float(rule.limit)
    low, high = rule.limit  # type: ignore[misc]
    return low <= value <= high


def _limit_text(rule: Rule) -> str:
    if rule.op == "le":
        return f"≤{rule.limit}"
    if rule.op == "ge":
        return f"≥{rule.limit}"
    low, high = rule.limit  # type: ignore[misc]
    return f"{low}~{high}"


def inspect_text(text: str, hero: str = "") -> dict[str, Any]:
    """对纯文本执行全部机械指标统计。"""
    body = re.sub(r"^\s*#.*$", "", text, flags=re.MULTILINE)
    paragraphs = [part.strip() for part in body.splitlines() if part.strip()]
    lengths = [len(re.sub(r"\s", "", part)) for part in paragraphs]
    compact = re.sub(r"\s", "", body)
    word_count = len(compact)

    number_units = NUMBER_UNIT_PATTERN.findall(text)
    repeated_units = sorted({item for item in number_units if number_units.count(item) > 1})
    hero_pattern = (
        re.compile(re.escape(hero) + r"[^。！？\n]{0,12}(?:" + PERC_PATTERN.pattern + r")")
        if hero else None
    )

    # 可定位片段：模板高频词 / 装逼不解释（这两类是「去 AI 味」高频问题）
    template_hits = [
        {"text": m.group(0), "snippet": _snippet(text, m)}
        for m in TEMPLATE_PATTERN.finditer(text)
    ]
    posture_hits = [
        {"text": m.group(0), "snippet": _snippet(text, m)}
        for m in POSTURE_PATTERN.finditer(text)
    ]

    return {
        "word_count": word_count,
        "perception": len(PERC_PATTERN.findall(text)),
        "hero_perception": len(hero_pattern.findall(text)) if hero_pattern else None,
        "per_500": round(len(PERC_PATTERN.findall(text)) / max(word_count / 500, 1), 1),
        "body_feeling": len(BODY_PATTERN.findall(text)),
        "anonymous_feedback": len(ANON_PATTERN.findall(text)),
        "dash": text.count("——"),
        "three": text.count("三"),
        "not_is": len(NOT_IS_PATTERN.findall(text)),
        "even": len(EVEN_PATTERN.findall(text)),
        "silence": len(SILENCE_PATTERN.findall(text)),
        "simile": len(SIMILE_PATTERN.findall(text)),
        "triple_enum": len(ENUM_PATTERN.findall(text)),
        "template_phrase": len(TEMPLATE_PATTERN.findall(text)),
        "posture": len(POSTURE_PATTERN.findall(text)),
        "markdown": len(MARKDOWN_PATTERN.findall(body)),
        "short_paragraphs": sum(length <= 15 for length in lengths),
        "max_short_run": _longest_short_run(lengths),
        "avg_paragraph": round(sum(lengths) / len(lengths), 1) if lengths else 0,
        "long_run": sum(
            1 for index in range(len(lengths) - 2)
            if all(length > 60 for length in lengths[index:index + 3])
        ),
        "opening_max": max(lengths[:3]) if lengths else 0,
        "longest_paragraph": max(lengths) if lengths else 0,
        "repeated_units": repeated_units,
        "opening_800_has_body": bool(BODY_PATTERN.search(compact[:800])),
        "template_hits": template_hits,
        "posture_hits": posture_hits,
    }


def evaluate(metrics: dict[str, Any], target: int | None) -> list[str]:
    """返回未通过项描述列表。"""
    failures: list[str] = []
    if target is not None:
        count = int(metrics["word_count"])
        if not target - 200 <= count <= target + 200:
            failures.append(f"字数={count}，要求 {target - 200}~{target + 200}")
    for rule in BASE_RULES:
        value = float(metrics[rule.key])
        if not _rule_passes(value, rule):
            failures.append(f"{rule.label}={metrics[rule.key]}，要求 {_limit_text(rule)}")
    if metrics["repeated_units"]:
        failures.append(f"重复时间量词={metrics['repeated_units']}")
    return failures


def run_checkup(text: str, *, target: int | None = None, hero: str = "") -> dict[str, Any]:
    """完整体检：指标 + 规则明细 + 结论。"""
    metrics = inspect_text(text, hero=hero)
    rules = [
        {
            "label": rule.label,
            "value": metrics[rule.key],
            "limit": _limit_text(rule),
            "passed": _rule_passes(float(metrics[rule.key]), rule),
        }
        for rule in BASE_RULES
    ]
    failures = evaluate(metrics, target)
    if target is not None:
        count = int(metrics["word_count"])
        rules.insert(0, {
            "label": "字数（目标±200）",
            "value": count,
            "limit": f"{target - 200}~{target + 200}",
            "passed": target - 200 <= count <= target + 200,
        })
    return {
        "passed": not failures,
        "metrics": metrics,
        "rules": rules,
        "failures": failures,
    }
