"""质量门禁与修订验收：机械规则 + 唯一七维盲评。

指标口径统一来自 `quality_metrics.analyze_text`；盲评统一来自
`quality_scoring.score_with_llm`。本模块只保留门禁规则、严重度与验收判据，
不再定义第二套指标或第二套 rubric。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.services.chapter_text import count_draft_words
from app.services.quality_metrics import analyze_text
from app.services.quality_scoring import (  # noqa: F401  （兼容旧调用）
    score_with_llm,
    style_quality_score,
)
from app.services.text_model import TextModelConfig


async def build_quality_rubric(
    chapter_title: str,
    chapter_body: str,
    story_premise: str,
    target_words: int | None,
    cfg: TextModelConfig,
) -> dict | None:
    """七维盲评（唯一 rubric）。target_words 保留在签名里兼容旧调用。"""
    return await score_with_llm(
        chapter_body,
        cfg,
        chapter_title=chapter_title,
        premise=story_premise,
    )



@dataclass(frozen=True)
class Rule:
    label: str
    key: str
    op: str
    limit: float | tuple[float, float]


# ─── 问题严重度（决定「要不要花 LLM 修」与「修完算不算更好」） ───────────
SEVERITY_HARD = "hard"    # 交付层：字数越界（客观、必须达标）
SEVERITY_STYLE = "style"  # 表达层：硬性 AI 指纹（产品卖点，但不阻断合格）


@dataclass(frozen=True)
class QualityItem:
    """一条机械检查问题（带严重度，便于验收判据按严重度而非条数比较）。"""
    code: str
    severity: str
    message: str


# ─── 规则分层（架构原则：AI指纹=硬性，全风格通用；风格偏好=软性，只展示不判失败） ───
# 硬性（出现即影响"合格"判定）：模板词、工整句式、金句收尾、破折号滥用、
# 字数偏差、重复时间量词——这些是 AI 指纹，任何风格都不该有。
# 软性（仅 metrics 展示，供风格模板/作者参考）：感知句密度、身体感官、比喻、
# 沉默回应、主角名连用、句长分布——这些是风格偏好（古龙流/对话流/极简流
# 都不会堆感知细节），不该由检测器强制，应交由「风格模板」决定。
HARD_RULES = (
    Rule("没有A没有B", "no_a_no_b", "le", 1),
    Rule("不是A是B", "not_is", "le", 1),
    Rule("连…都/也", "even", "le", 1),
    Rule("那字开头句", "that_start", "le", 1),
    Rule("装逼不解释", "posture", "le", 0),
    Rule("结尾升华句", "thesis_tail", "le", 0),
    Rule("Markdown残留", "markdown", "le", 0),
    Rule("模板高频词", "template_phrase", "le", 0),
    Rule("AI味词密度/500字", "flavor_per_500", "le", 1),
    Rule("顿号三连", "triple_enum", "le", 1),
    Rule("破折号(叙述)", "dash_narrative", "le", 5),
    Rule("对话占比%", "dialogue_pct", "range", (0, 75)),
)

SOFT_RULES = (
    Rule("感知句", "perception", "ge", 12),
    Rule("感知/500字", "per_500", "ge", 2),
    Rule("身体反应", "body_feeling", "le", 1),
    Rule("无名反馈", "anonymous_feedback", "le", 0),
    Rule("主角名连用", "hero_repeat", "le", 3),
    Rule("沉默回应", "silence", "le", 3),
    Rule("比喻像…", "simile", "le", 3),
    Rule("对话占比%", "dialogue_pct", "ge", 20),
    Rule("平均句长", "avg_sentence", "range", (8, 22)),
    Rule("最长句", "longest_sentence", "le", 65),
    Rule("平均段长", "avg_paragraph", "range", (25, 75)),
)


def html_to_plain(html: str) -> str:
    """章节 HTML → 纯文本（统一实现，见 chapter_text.html_to_text）。"""
    from app.services.chapter_text import html_to_text

    return html_to_text(html)


def inspect_text(text: str, hero: str = "") -> dict:
    """兼容旧调用：所有指标来自 quality_metrics.analyze_text（唯一口径）。"""
    return analyze_text(text, hero)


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


def check_chapter_quality_items(
    html: str, *, hero: str = "", target: int | None = None
) -> tuple[dict, list[QualityItem]]:
    """机械检查（结构化版）：每条问题带严重度，供「要不要修 / 修完算不算更好」判定。

    严重度分两档（2026-09-23 定标，依据书 118 的 13 次真实修订调用）：
    - hard：**字数越界**。客观、必须达标，且值得为它花一次 LLM 修订。
    - style：**硬性 AI 指纹**（模板词/破折号/工整句式/重复量词…）。是产品卖点，
      值得修，但**不阻断合格**，也不该单独触发修复（1 条破折号花 25 秒去修不值）。
    修完择优时先比 hard、再比 style —— 旧实现只数总条数，导致「修好字数但多一条
    AI 味」被判无改善而丢掉，而「修好一条 AI 味但字数仍超标」却算改善照收
    （书 118 第 7 章 3354 字 vs 目标 2000 就是这样入的库）。
    """
    text = html_to_plain(html)
    metrics = inspect_text(text, hero)
    metrics["word_count"] = count_draft_words(html)
    items: list[QualityItem] = []
    if target is not None:
        count = int(metrics["word_count"])
        if not target - 200 <= count <= target + 200:
            items.append(QualityItem(
                code="length",
                severity=SEVERITY_HARD,
                message=f"字数={count}，要求 {target - 200}~{target + 200}",
            ))
    for rule in HARD_RULES:
        value = float(metrics[rule.key])
        if not _rule_passes(value, rule):
            items.append(QualityItem(
                code=rule.key,
                severity=SEVERITY_STYLE,
                message=f"{rule.label}={metrics[rule.key]}（要求 {_limit_text(rule)}）",
            ))
    repeated = metrics["repeated_units"]
    if repeated:
        items.append(QualityItem(
            code="repeated_time_unit",
            severity=SEVERITY_STYLE,
            message=f"重复时间量词={repeated}",
        ))
    repeat_sentence = int(metrics.get("repeat_sentence") or 0)
    if repeat_sentence:
        top = (metrics.get("repeat_sentence_detail") or [])[:2]
        snippet = "；".join(f"「{d['text'][:24]}」×{d['count']}" for d in top)
        items.append(QualityItem(
            code="repeat_sentence",
            severity=SEVERITY_STYLE,
            message=f"同句复述 {repeat_sentence} 处（{snippet}）",
        ))
    event_restatement = int(metrics.get("event_restatement") or 0)
    if event_restatement:
        top = (metrics.get("event_restatement_detail") or [])[:1]
        snippet = (
            f"「{top[0]['a'][:18]}…」→「{top[0]['b'][:18]}…」" if top else ""
        )
        verbs = "、".join(top[0]["verbs"]) if top else ""
        items.append(QualityItem(
            code="event_restatement",
            severity=SEVERITY_STYLE,
            message=f"相邻段同事件复述 {event_restatement} 处（{verbs}：{snippet}）",
        ))
    # 2026-12-14：比喻密度接入质量项。此前 simile 只在 SOFT_RULES/metrics 里，
    # objective_slop_items 里对 code == "simile" 的判断永远不会触发；真实样章
    # 出现 8~18 句比喻却既无提示也无修复。提示词现由声音家族 voice_vector 决定
    # 目标（各家族上限 ≤2/千字，L0 不再写死章内数量）。
    # 不把 simile 当硬门：2/千字以内交给文风参数；超出才作为 style 级局部清理信号。
    simile_density = float(metrics.get("simile_per_1000") or 0.0)
    if simile_density > 2.0:
        items.append(QualityItem(
            code="simile",
            severity=SEVERITY_STYLE,
            message=f"比喻密度/千字={simile_density:.2f}（上限 2/千字）",
        ))
    return metrics, items


def check_chapter_quality(html: str, *, hero: str = "", target: int | None = None) -> tuple[dict, list[str]]:
    """机械检查章节质量。返回 (metrics, failures)。

    failures 只含**硬性 AI 指纹**（全风格通用：模板词/工整句式/破折号/字数）；
    风格性指标（感知句密度/句长/比喻等）在 metrics 里展示但不判失败——
    细节多少是风格模板的职责，检测器不越权。
    需要区分严重度时用 `check_chapter_quality_items`。
    """
    metrics, items = check_chapter_quality_items(html, hero=hero, target=target)
    return metrics, [item.message for item in items]


def severity_rank(items: list[QualityItem]) -> tuple[int, int]:
    """(hard 条数, style 条数)。元组比较即「先看硬伤，再看表达层」。"""
    hard = sum(1 for i in items if i.severity == SEVERITY_HARD)
    style = sum(1 for i in items if i.severity == SEVERITY_STYLE)
    return hard, style


def should_attempt_revision(
    items: list[QualityItem],
    *,
    max_items: int = 6,
    style_trigger: int = 3,
) -> tuple[bool, str]:
    """值不值得花一次 LLM 修订（纯函数）。返回 (是否修, 理由)。

    旧实现只看「有没有问题」，于是 1 条破折号也会调一次修订 —— 实测书 118 的
    9 章里 4 次属于这种（~25 秒/次，且其中八成没有带来改善）。
    """
    if not items:
        return False, "no-issue"
    hard, style = severity_rank(items)
    if hard > 0:
        return True, "hard"
    if len(items) > max_items:
        return False, "too-many"
    if style >= style_trigger:
        return True, "style-batch"
    return False, "below-threshold"


def accept_revision(
    *,
    cand_items: list[QualityItem],
    cur_items: list[QualityItem],
    cand_template_count: int = 0,
    cur_template_count: int = 0,
    cand_length_distance: int = 0,
    cur_length_distance: int = 0,
) -> tuple[bool, str]:
    """修订验收（纯函数）：候选稿是否比现稿更好。返回 (是否接受, 理由)。

    判据（2026-11-08 修订，避免「字数修好、文字变差」）：
    - 硬伤更少且表达层不增加 → 接受；
    - 硬伤更少但表达层变多/模板词回退 → 拒绝并标人工复核，不拿字数换文字质感；
    - 硬伤相同、字数仍越界 → 仅当净向区间靠近且没有新增硬伤、表达层或模板词才接受；
    - 其余硬伤相同 → 表达层更少 且 未引入新模板词 → 接受；
    - 硬伤变多 → 拒绝；
    - 两项都没变 → 拒绝（无改善，别再花下一次调用）。
    """
    hard_c, style_c = severity_rank(cand_items)
    hard_u, style_u = severity_rank(cur_items)
    if hard_c < hard_u:
        if style_c > style_u or cand_template_count > cur_template_count:
            return False, "hard-improved-style-regressed"
        return True, "hard-improved"
    if hard_c > hard_u:
        return False, "hard-regressed"
    cur_hard_codes = {item.code for item in cur_items if item.severity == SEVERITY_HARD}
    cand_hard_codes = {item.code for item in cand_items if item.severity == SEVERITY_HARD}
    if (
        "length" in cur_hard_codes
        and "length" in cand_hard_codes
        and cand_hard_codes <= cur_hard_codes
        and 0 < cand_length_distance < cur_length_distance
        and style_c <= style_u
        and cand_template_count <= cur_template_count
    ):
        return True, "length-closer"
    # 同是字数硬伤时，不许拿「表达层少一条」换「字数离目标更远」
    if (
        "length" in cur_hard_codes
        and "length" in cand_hard_codes
        and cand_length_distance > cur_length_distance
        and style_c < style_u
    ):
        return False, "length-regressed"
    if style_c < style_u and cand_template_count <= cur_template_count:
        return True, "style-improved"
    if style_c < style_u:
        return False, "template-regressed"
    return False, "no-improvement"


def soft_warnings(metrics: dict) -> list[str]:
    """风格性指标的软性提示（不判失败，供作者/风格模板参考）。"""
    warns: list[str] = []
    for rule in SOFT_RULES:
        value = float(metrics[rule.key])
        if not _rule_passes(value, rule):
            warns.append(f"{rule.label}={metrics[rule.key]}（参考 {_limit_text(rule)}）")
    return warns
