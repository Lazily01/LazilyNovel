"""统一章节质量控制器：写作、自动修复、按钮修复和作者改稿共用一套判定。

设计边界：
- 契约/机械/短剧结构门负责提供证据；
- 本控制器负责决定“要不要修、候选稿能不能收、原来通过的项有没有回退”；
- LLM 只提供语义证据或补丁内容，不能自己给自己发合格证。

核心原则是“先保住已通过质量，再谈改善”。任何新稿只要让一条原先通过的
硬项或交付项回退，就直接拒绝，而不是用问题总数相抵。
"""
from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher
from dataclasses import dataclass, field, replace

from app.services.chapter_contract import (
    ChapterContract,
    ContractResult,
    check_contract,
    word_range_bounds,
)
from app.services.chapter_quality import (
    QualityItem,
    accept_revision,
    check_chapter_quality_items,
    severity_rank,
    should_attempt_revision,
)
from app.services.quality_metrics import TEMPLATE_PATTERN, cross_chapter_repeats
from app.services.style_baseline import REVISE_PAIR_DRIFT_LIMIT, paired_drift
from app.services.chapter_text import count_draft_words


_PARAGRAPH_SPLIT = re.compile(r"\n+")


@dataclass(frozen=True)
class QualityPolicy:
    """一本书/一类操作的质量策略，不再散落在各个调用点。"""

    max_repair_attempts: int = 1
    max_semantic_checks: int = 1
    min_patch_preservation: float = 0.55
    max_style_drift: float = REVISE_PAIR_DRIFT_LIMIT
    # 2026-12-14：从 0.20 提到 0.35。字数门允许目标 ±200（2000 字目标下限 1800 =
    # 缺口 10%），旧策略却在缺口 >20%（<1600）时就拒绝扩写：1579 字的稿子既过不了
    # 字数门、又不允许扩写，必然整章拒稿。现在只对「不到目标 65%（半个多章）」才放弃自动补写。
    max_append_deficit_ratio: float = 0.35
    protect_passing_items: bool = True

    @classmethod
    def auto_chapter(cls) -> "QualityPolicy":
        return cls()

    @classmethod
    def author_edit(cls) -> "QualityPolicy":
        # 作者明确要求改稿，允许更大改动；仍然禁止已通过项回退和文风跑飞。
        return cls(min_patch_preservation=0.30)

    def allows_append(self, current_words: int, target_words: int | None) -> bool:
        """缺口超过目标 35% 时不再补写，避免把不到半章的草稿硬贴成整章。"""
        if not target_words or target_words <= 0:
            return False
        deficit = max(0, target_words - current_words)
        return deficit <= target_words * self.max_append_deficit_ratio


@dataclass(frozen=True)
class ChapterQualitySnapshot:
    text: str
    items: tuple[QualityItem, ...] = ()
    contract_results: tuple[ContractResult, ...] = ()
    metrics: dict = field(default_factory=dict)

    @property
    def failure_codes(self) -> frozenset[str]:
        return frozenset(item.code for item in self.items)

    @property
    def failure_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self.items:
            counts[item.code] = counts.get(item.code, 0) + 1
        return counts

    @property
    def hard_failed(self) -> tuple[QualityItem, ...]:
        return tuple(item for item in self.items if item.severity == "hard")

    @property
    def style_failed(self) -> tuple[QualityItem, ...]:
        return tuple(item for item in self.items if item.severity == "style")

    @property
    def hard_count(self) -> int:
        return len(self.hard_failed)


@dataclass(frozen=True)
class QualityDecision:
    accepted: bool
    reason: str
    regressions: tuple[str, ...] = ()
    preserved_ratio: float = 1.0
    style_drift: float | None = None


def evaluate_chapter_quality(
    text: str,
    *,
    contract: ChapterContract | None,
    hero: str = "",
) -> ChapterQualitySnapshot:
    """零 LLM 生成一份可比较的质量快照。"""
    results = tuple(check_contract(text, contract)) if contract is not None else ()
    items = [
        QualityItem(code=result.item_id, severity=result.severity, message=result.detail)
        for result in results
        if not result.ok
    ]
    # 字数已由契约判定，机械层传 target=None，避免同一个问题重复出现。
    metrics, mechanical = check_chapter_quality_items(text, hero=hero, target=None)
    items.extend(mechanical)
    return ChapterQualitySnapshot(
        text=text,
        items=tuple(items),
        contract_results=results,
        metrics=metrics,
    )


def attach_cross_chapter_repeat(
    snapshot: ChapterQualitySnapshot,
    text: str,
    previous_texts: list[str] | tuple[str, ...] | None,
) -> tuple[ChapterQualitySnapshot, list[str]]:
    """给已有质量快照插入跨章重复项（按当前文本现算，避免携带旧快照）。

    每一处重复单独成项：验收逻辑按 item 数比较 style 数，若把 N 处压成一个二元项，
    「1 处→5 处」会被当成没有回归，「5 处→1 处」会被当成没有改善。
    """
    repeats = cross_chapter_repeats(text, previous_texts)
    if not repeats:
        return snapshot, []
    items = tuple(
        QualityItem(
            code="cross_chapter_repeat",
            severity="style",
            message=f"与前文重复句：{repeat[:40]}",
        )
        for repeat in repeats
    )
    return replace(snapshot, items=tuple(snapshot.items) + items), repeats


def evaluate_chapter_quality_with_continuity(
    text: str,
    *,
    contract: ChapterContract | None,
    hero: str = "",
    previous_texts: list[str] | tuple[str, ...] | None = None,
) -> tuple[ChapterQualitySnapshot, list[str]]:
    """质量快照 + 跨章重复（before/after 统一入口，防止候选稿漏算同一项）。"""
    snapshot = evaluate_chapter_quality(text, contract=contract, hero=hero)
    return attach_cross_chapter_repeat(snapshot, text, previous_texts)


def repairable_items(snapshot: ChapterQualitySnapshot) -> tuple[QualityItem, ...]:
    """词面交付线索只报告，不能凑够三项就触发付费改稿。"""
    heuristic_codes = {r.item_id for r in snapshot.contract_results if r.severity == "style"}
    eligible = tuple(item for item in snapshot.items if item.code not in heuristic_codes)
    hard = tuple(item for item in eligible if item.severity == "hard")
    return hard or eligible


def should_repair(snapshot: ChapterQualitySnapshot, *, allow_style: bool = False) -> tuple[bool, str]:
    """自动修复准入：默认只修客观硬伤（字数、规范名），不自动修文风/AI味。

    2026-11-08 调整原因：真实样章里 style-only 自动补丁经常把口语改得更平、
    把短句改长，机械项减少但读起来更差；文风问题应作为“诊断/建议”给作者，
    或走带作者文风基准的整段重写，不能靠逐条打补丁冒充质量提升。
    """
    items = repairable_items(snapshot)
    if not allow_style:
        items = tuple(item for item in items if item.severity == "hard")
    return should_attempt_revision(list(items))


def objective_slop_items(
    snapshot: ChapterQualitySnapshot, *, ignore_hard: bool = False,
) -> tuple[QualityItem, ...]:
    """仅提取客观 AI 痕迹项（模板词/总结结尾/重复段/残留markdown/过密比喻/超长砖头段/机械硬规则）。

    不碰对话占比、平均句长等主观风格分布项，只用于局部段落手术刀微修，
    避免 Goodhart 式全章重写改毁文风。2026-12-15 质量网格显示残留最多的是
    「那…开头」「连…都/也」「重复时间量词」「顿号三连」等机械指纹，把这类
    可指到原句的硬规则也纳入 slop，补丁才知道该改哪几句。
    ignore_hard=True 用于 polish 的前后对比：即使还有硬伤，也要能比较 slop 是否净减少，
    否则「硬伤+模板词 → 修好硬伤且清掉模板词」会因为 before_slop 被强行置 0 而永远拒绝。
    """
    if snapshot.hard_count > 0 and not ignore_hard:
        return ()
    slop: list[QualityItem] = []
    for item in snapshot.items:
        if item.code in (
            "template_phrase",
            "flavor_per_500",
            "thesis_tail",
            "markdown",
            "posture",
            "template",
            "thesis_ending",
            "duplicate",
            "repeat_sentence",
            "event_restatement",
            "cross_chapter_repeat",
            "long_para",
            "longest_paragraph",
            "style_para_max",
            "even",
            "that_start",
            "not_is",
            "no_a_no_b",
            "triple_enum",
            "repeated_time_unit",
        ):
            slop.append(item)
        elif item.code == "simile" and float(snapshot.metrics.get("simile_per_1000") or 0.0) >= 1.5:
            slop.append(item)
    return tuple(slop)


def _slop_severity(snapshot: ChapterQualitySnapshot, items: tuple[QualityItem, ...]) -> float:
    """局部微修的严重度：项数相同时仍能识别密度/次数实质下降。"""
    metrics = snapshot.metrics or {}
    score = 0.0
    for item in items:
        code = item.code
        if code == "simile":
            score += 2.0 + float(metrics.get("simile_per_1000") or 0.0)
        elif code == "flavor_per_500":
            score += 2.0 + float(metrics.get("flavor_per_500") or 0.0)
        elif code == "template_phrase":
            score += 5.0 + float(metrics.get("template_phrase") or 0.0)
        elif code == "event_restatement":
            score += 3.0 * max(1, int(metrics.get("event_restatement") or 1))
        elif code == "repeat_sentence":
            score += 3.0 * max(1, int(metrics.get("repeat_sentence") or 1))
        elif code == "cross_chapter_repeat":
            score += 4.0
        else:
            score += 2.0
    return score


def judge_style_polish(
    before: ChapterQualitySnapshot,
    after: ChapterQualitySnapshot,
    *,
    target_words: int | None,
    policy: QualityPolicy | None = None,
) -> QualityDecision:
    """局部去 AI 手术刀验收：严格保段率 + 客观痕迹净减少，且禁止任何合同/字数/硬项回退。"""
    base_decision = judge_auto_repair(before, after, target_words=target_words, policy=policy)
    if not base_decision.accepted and base_decision.reason != "no-improvement":
        return base_decision
    if base_decision.preserved_ratio < 0.68:
        return QualityDecision(
            accepted=False,
            reason="polish-changed-too-much",
            preserved_ratio=base_decision.preserved_ratio,
            style_drift=base_decision.style_drift,
        )
    before_items = objective_slop_items(before, ignore_hard=True)
    after_items = objective_slop_items(after, ignore_hard=True)
    improved = len(after_items) < len(before_items)
    if not improved and len(after_items) == len(before_items) and after_items:
        # 项数相同（例如比喻仍高于阈值但密度明显下降）：要求严重度至少降 20%。
        improved = _slop_severity(after, after_items) <= _slop_severity(before, before_items) * 0.80

    def _dialogue_ok(snapshot: ChapterQualitySnapshot) -> bool | None:
        for result in snapshot.contract_results:
            if result.item_id == "style_dialogue_ratio":
                return result.ok
        return None

    ratio_fixed = _dialogue_ok(before) is False and _dialogue_ok(after) is True
    if not improved and ratio_fixed and len(after_items) <= len(before_items):
        # 对话占比从越界修回声线区间，且没有带出更多 AI 痕迹项 → 算实质改善。
        improved = True
    if not improved:
        return QualityDecision(
            accepted=False,
            reason="slop-not-reduced",
            preserved_ratio=base_decision.preserved_ratio,
            style_drift=base_decision.style_drift,
        )
    return QualityDecision(
        accepted=True,
        reason="style-polish-improved",
        preserved_ratio=base_decision.preserved_ratio,
        style_drift=base_decision.style_drift,
    )


def _paragraph_key(paragraph: str) -> str:
    normalized = re.sub(r"\s+", "", paragraph)
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()


def paragraph_preservation(before: str, after: str) -> float:
    """不改段落的比例。定向补丁应接近 1，整章重采样会明显下降。"""
    before_parts = [_paragraph_key(p) for p in _PARAGRAPH_SPLIT.split(before or "") if p.strip()]
    after_parts = [_paragraph_key(p) for p in _PARAGRAPH_SPLIT.split(after or "") if p.strip()]
    if not before_parts:
        return 0.0 if after_parts else 1.0
    after_pool: dict[str, int] = {}
    for key in after_parts:
        after_pool[key] = after_pool.get(key, 0) + 1
    preserved = 0
    for key in before_parts:
        count = after_pool.get(key, 0)
        if count:
            preserved += 1
            after_pool[key] = count - 1
    # 以原稿段落为分母：纯扩写只要原段落都保留，也应算 100% 保留；
    # 删除和替换则会让比例真实下降。
    paragraph_ratio = preserved / max(len(before_parts), 1)
    if len(before_parts) == 1 and len(after_parts) == 1:
        char_ratio = SequenceMatcher(
            None, re.sub(r"\s+", "", before), re.sub(r"\s+", "", after),
            autojunk=False,
        ).ratio()
        return max(paragraph_ratio, char_ratio)
    return paragraph_ratio


def _contract_regressions(
    before: ChapterQualitySnapshot,
    after: ChapterQualitySnapshot,
) -> tuple[str, ...]:
    if not before.contract_results:
        return ()
    after_by_id = {result.item_id: result for result in after.contract_results}
    return tuple(
        result.item_id
        for result in before.contract_results
        if result.ok and after_by_id.get(result.item_id) is not None
        and not after_by_id[result.item_id].ok
    )


def _new_failure_codes(
    before: ChapterQualitySnapshot,
    after: ChapterQualitySnapshot,
) -> tuple[str, ...]:
    """同 code 的条数增加也算回归——不能只看「是否出现新 code」。"""
    before_counts = before.failure_counts
    after_counts = after.failure_counts
    return tuple(sorted(
        code for code, count in after_counts.items()
        if count > before_counts.get(code, 0)
    ))


def _length_distance(snapshot: ChapterQualitySnapshot, target_words: int | None) -> int:
    if not target_words:
        return 0
    lo, hi = word_range_bounds(target_words)
    words = count_draft_words(snapshot.text)
    return max(lo - words, words - hi, 0)


def judge_auto_repair(
    before: ChapterQualitySnapshot,
    after: ChapterQualitySnapshot,
    *,
    target_words: int | None,
    policy: QualityPolicy | None = None,
    allow_length_style_tradeoff: bool = False,
) -> QualityDecision:
    """自动修复候选稿：必须改善目标问题，同时不许让旧质量回退。

    allow_length_style_tradeoff 只给「偏短补写」用：补写把唯一硬伤（字数）
    补进区间、却多带出一两条风格项时，接受「全章可交付 + 文风待改」，
    好过卡在 1667 字整章拒写（2026-12-15 质量网格 flash urban r3 实测）。
    普通修补仍默认 False，保持「不拿字数换文字质感」的旧约束。
    """
    policy = policy or QualityPolicy.auto_chapter()
    heuristic_codes = {
        result.item_id
        for result in (*before.contract_results, *after.contract_results)
        if result.severity == "style"
    }
    fixing_hard = before.hard_count > 0 and after.hard_count < before.hard_count
    regressions = _contract_regressions(before, after)
    new_failures = _new_failure_codes(before, after)
    if fixing_hard:
        regressions = tuple(code for code in regressions if code not in heuristic_codes)
        new_failures = tuple(code for code in new_failures if code not in heuristic_codes)
    hard_codes = {
        item.code for item in after.items if item.severity == "hard"
    } | {
        result.item_id for result in after.contract_results
        if result.severity == "hard" and not result.ok
    }
    length_only_tradeoff = bool(
        allow_length_style_tradeoff
        and fixing_hard
        and after.hard_count == 0
        and not any(code in hard_codes for code in (*regressions, *new_failures))
    )
    if policy.protect_passing_items and (regressions or new_failures) and not length_only_tradeoff:
        return QualityDecision(
            accepted=False,
            reason="quality-regressed",
            regressions=tuple(dict.fromkeys((*regressions, *new_failures))),
        )

    preserved = paragraph_preservation(before.text, after.text)
    if preserved < policy.min_patch_preservation:
        return QualityDecision(
            accepted=False,
            reason="too-much-unrequested-change",
            regressions=regressions,
            preserved_ratio=preserved,
        )

    drift = paired_drift(before.text, after.text)
    if drift is not None and drift > policy.max_style_drift:
        return QualityDecision(
            accepted=False,
            reason="style-drift",
            regressions=regressions,
            preserved_ratio=preserved,
            style_drift=drift,
        )

    if length_only_tradeoff and (regressions or new_failures):
        return QualityDecision(
            accepted=True,
            reason="length-improved-style-flagged",
            regressions=tuple(dict.fromkeys((*regressions, *new_failures))),
            preserved_ratio=preserved,
            style_drift=drift,
        )

    cand_items = [
        item for item in after.items
        if not (fixing_hard and item.code in heuristic_codes)
    ]
    cur_items = [
        item for item in before.items
        if not (fixing_hard and item.code in heuristic_codes)
    ]
    accepted, reason = accept_revision(
        cand_items=cand_items,
        cur_items=cur_items,
        cand_template_count=len(TEMPLATE_PATTERN.findall(after.text)),
        cur_template_count=len(TEMPLATE_PATTERN.findall(before.text)),
        cand_length_distance=_length_distance(after, target_words),
        cur_length_distance=_length_distance(before, target_words),
    )
    return QualityDecision(
        accepted=accepted,
        reason=reason,
        preserved_ratio=preserved,
        style_drift=drift,
    )


def judge_author_edit(
    before: ChapterQualitySnapshot,
    after: ChapterQualitySnapshot,
    *,
    policy: QualityPolicy | None = None,
) -> QualityDecision:
    """作者明确改稿：不要求问题数量下降，但不许破坏已通过项或整章重采样。"""
    policy = policy or QualityPolicy.author_edit()
    regressions = _contract_regressions(before, after)
    new_failures = _new_failure_codes(before, after)
    if policy.protect_passing_items and (regressions or new_failures):
        return QualityDecision(
            accepted=False,
            reason="quality-regressed",
            regressions=tuple(dict.fromkeys((*regressions, *new_failures))),
        )

    preserved = paragraph_preservation(before.text, after.text)
    if preserved < policy.min_patch_preservation:
        return QualityDecision(
            accepted=False,
            reason="too-much-unrequested-change",
            regressions=regressions,
            preserved_ratio=preserved,
        )

    drift = paired_drift(before.text, after.text)
    if drift is not None and drift > policy.max_style_drift:
        return QualityDecision(
            accepted=False,
            reason="style-drift",
            regressions=regressions,
            preserved_ratio=preserved,
            style_drift=drift,
        )
    return QualityDecision(
        accepted=True,
        reason="author-edit-safe",
        preserved_ratio=preserved,
        style_drift=drift,
    )


def severity_summary(snapshot: ChapterQualitySnapshot) -> tuple[int, int]:
    return severity_rank(list(snapshot.items))
