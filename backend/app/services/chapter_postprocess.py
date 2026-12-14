"""章节正文确定性后处理（零 LLM 成本）：写章 / 抛光 / 修订 / 直连质量门共用一套顺序。

顺序固定：重复段去重 → 超长砖头段拆分 → 手机短段 → 引号统一 → 叙述破折号限额
→（可选）交付契约的确定性纠偏 → 重新评估质量快照。
任何入口都不要再各自手写这一段，否则顺序/计数会漂移。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class DeterministicFixResult:
    body: str
    snapshot: Any
    counts: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return any(self.counts.values()) or bool(self.notes)


def _normalize_once(body: str, *, quote_prefer_corner: bool | None) -> tuple[str, dict[str, int]]:
    from app.services.chapter_text import (
        cap_narrative_dashes,
        dedup_repeated_paragraphs,
        normalize_brick_paragraphs,
        normalize_mobile_paragraphs,
        unify_dialogue_quotes,
    )

    counts: dict[str, int] = {}
    for key, fn in (
        ("dedup", dedup_repeated_paragraphs),
        ("brick", normalize_brick_paragraphs),
        ("mobile", normalize_mobile_paragraphs),
    ):
        fixed, count = fn(body)
        if count > 0:
            body = fixed
            counts[key] = count
    fixed, count = unify_dialogue_quotes(body, prefer_corner=quote_prefer_corner)
    if count > 0:
        body = fixed
        counts["quote"] = count
    fixed, count = cap_narrative_dashes(body)
    if count > 0:
        body = fixed
        counts["dash"] = count
    return body, counts


def normalize_and_evaluate(
    body: str,
    *,
    contract: Any,
    hero: str = "",
    quote_prefer_corner: bool | None = None,
    include_canon_fix: bool = True,
) -> DeterministicFixResult:
    """执行确定性后处理并返回最新正文与质量快照。

    include_canon_fix=True 时额外做交付契约的角色名/称谓等零成本纠偏
    （只作用于当前未通过的契约项）；抛光/修订后的二次清理传 False，
    与旧链路行为一致。
    """
    from app.services.chapter_quality_controller import evaluate_chapter_quality

    body, counts = _normalize_once(body, quote_prefer_corner=quote_prefer_corner)
    snapshot = evaluate_chapter_quality(body, contract=contract, hero=hero)
    notes: list[str] = []

    if include_canon_fix:
        from app.services.chapter_repair import deterministic_canon_fix

        verdicts = list(snapshot.contract_results)
        failed = [result for result in verdicts if not result.ok] if verdicts else []
        fixed = deterministic_canon_fix(body, failed, contract)
        if fixed is not None:
            body, note = fixed
            snapshot = evaluate_chapter_quality(body, contract=contract, hero=hero)
            notes.append(str(note))
            counts["canon_fix"] = 1

    return DeterministicFixResult(body=body, snapshot=snapshot, counts=counts, notes=notes)
