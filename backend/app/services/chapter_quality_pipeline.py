"""写作质量流水线共享入口：确定性后处理、跨章评估、一次定向修复与验收。

此前对话主链（modes._quality_pass）和直连质量门（chapter_writer._run_quality_gate）
各自拼一套「规范化 → 评估 → 候选 → judge → 再规范化」流程，规则/连续性容易漂移。
本模块把这段共用逻辑收成唯一实现；两条入口只保留各自的编排/预算/回执差异。
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import logging
from typing import Any

from app.services.chapter_contract import word_range_bounds
from app.services.chapter_postprocess import DeterministicFixResult, normalize_and_evaluate
from app.services.chapter_quality_controller import (
    ChapterQualitySnapshot,
    QualityDecision,
    QualityPolicy,
    _contract_regressions,
    _new_failure_codes,
    _slop_severity,
    attach_cross_chapter_repeat,
    evaluate_chapter_quality_with_continuity,
    judge_auto_repair,
    judge_style_polish,
    objective_slop_items,
    repairable_items,
)
from app.services.chapter_text import count_draft_words

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NormalizedQualityBody:
    body: str
    snapshot: ChapterQualitySnapshot
    cross_repeats: tuple[str, ...]
    fixed: DeterministicFixResult


@dataclass(frozen=True)
class RepairOutcome:
    body: str
    snapshot: ChapterQualitySnapshot
    accepted: bool
    reason: str
    repair_kind: str
    repair_units: int
    candidate_snapshot: ChapterQualitySnapshot | None = None
    decision: QualityDecision | None = None
    error: str = ""
    before_words: int = 0
    candidate_words: int = 0

    @property
    def changed(self) -> bool:
        return self.accepted


def previous_texts_from_info(info: dict[str, Any]) -> list[str]:
    """统一取跨章重复检测的前文：优先最近几章完整原文，旧调用回退上一章摘要。"""
    return list(info.get("previous_chapter_texts") or []) or [
        str(info.get("prev_source_excerpt") or info.get("prev_ending") or "")
    ]


def normalize_body_for_quality(
    body: str,
    *,
    contract: Any,
    hero: str = "",
    quote_prefer_corner: bool | None = None,
    include_canon_fix: bool = True,
    previous_texts: list[str] | tuple[str, ...] | None = None,
) -> NormalizedQualityBody:
    """确定性后处理 + 带跨章重复项的质量快照（唯一入口）。"""
    fixed = normalize_and_evaluate(
        body,
        contract=contract,
        hero=hero,
        quote_prefer_corner=quote_prefer_corner,
        include_canon_fix=include_canon_fix,
    )
    snapshot, repeats = attach_cross_chapter_repeat(fixed.snapshot, fixed.body, previous_texts)
    return NormalizedQualityBody(
        body=fixed.body,
        snapshot=snapshot,
        cross_repeats=tuple(repeats),
        fixed=fixed,
    )


def evaluate_with_continuity(
    text: str,
    *,
    contract: Any,
    hero: str = "",
    previous_texts: list[str] | tuple[str, ...] | None = None,
) -> tuple[ChapterQualitySnapshot, tuple[str, ...]]:
    snapshot, repeats = evaluate_chapter_quality_with_continuity(
        text, contract=contract, hero=hero, previous_texts=previous_texts,
    )
    return snapshot, tuple(repeats)


def finalize_accepted_repair(
    candidate_text: str,
    *,
    contract: Any,
    hero: str = "",
    quote_prefer_corner: bool | None = None,
    previous_texts: list[str] | tuple[str, ...] | None = None,
) -> tuple[str, ChapterQualitySnapshot]:
    """接受修订后的统一收口：再跑确定性后处理并重新评估（不丢跨章项）。"""
    normalized = normalize_and_evaluate(
        candidate_text,
        contract=contract,
        hero=hero,
        quote_prefer_corner=quote_prefer_corner,
        include_canon_fix=False,
    )
    snapshot, _ = attach_cross_chapter_repeat(normalized.snapshot, normalized.body, previous_texts)
    return normalized.body, snapshot


def repairable_failures(snapshot: ChapterQualitySnapshot, *, limit: int = 6) -> list[str]:
    """硬伤优先的修复失败文案（主链/直连质量门共用同一排序与截断）。

    文案带上原文命中句/词，补丁模型不必猜「连…都/也=3」指的是哪三句。
    """
    items = sorted(
        repairable_items(snapshot),
        key=lambda item: item.severity != "hard",
    )
    return slop_repair_hints(snapshot.text, items[:limit], limit=limit)


def expansion_ask_words(current_words: int, target_words: int | None) -> int:
    """偏短补写时给模型的补写量：按缺口的 0.5 倍问，并保证够到下限。

    实测（2026-12-15 质量网格）：补写模型倾向写到要求字数的约 1.8~2.5 倍。
    按缺口原值或 0.7 倍要字数，1754/1884 字的稿子会被补到 2380~2640 字直接越过 +200
    上限而拒收。按缺口一半要，并保底「补到下限上方 20 字」，既能在模型正常落笔时
    进区间，也给自然扩写留出不超过 ±200 的余量。
    """
    if not target_words or current_words >= target_words:
        return 0
    gap = target_words - current_words
    headroom = max(0, target_words + 200 - current_words)
    needed_to_lower = max(0, target_words - 200 - current_words)
    floor = max(80, needed_to_lower + 20)
    return min(headroom, max(floor, round(gap * 0.5)))


def slop_repair_hints(body: str, items: list[Any] | tuple[Any, ...], *, limit: int = 4) -> list[str]:
    """把「模板词=3 / 比喻超标 / 机械句式」展开成带段落号 [P#] 的命中文案，补丁模型才知道改哪里。"""
    import re as _re

    from app.services.chapter_writer import _split_patch_paragraphs
    from app.services.quality_metrics import (
        ENUM_PATTERN,
        EVEN_PATTERN,
        FLAVOR_PATTERN,
        NO_NO_PATTERN,
        NOT_IS_PATTERN,
        TEMPLATE_PATTERN,
        _SIMILE_RE,
        split_sentences,
    )

    paragraphs = _split_patch_paragraphs(body or "")

    def _unique(values: list[str], *, cap: int = 6) -> list[str]:
        return list(dict.fromkeys(v.strip() for v in values if str(v).strip()))[:cap]

    def _fmt_pids(pids: list[int], *, cap: int = 6) -> str:
        unique = list(dict.fromkeys(pids))[:cap]
        if not unique:
            return ""
        return "（" + "、".join(f"[P{pid}]" for pid in unique) + "）"

    def _pids_for_terms(terms: list[str], *, cap: int = 6) -> str:
        if not terms or not paragraphs:
            return ""
        hits = [
            idx for idx, para in enumerate(paragraphs, 1)
            if any(term in para for term in terms)
        ]
        return _fmt_pids(hits, cap=cap)

    def _pids_for_regex(pattern: _re.Pattern[str], *, cap: int = 6) -> str:
        hits = [idx for idx, para in enumerate(paragraphs, 1) if pattern.search(para)]
        return _fmt_pids(hits, cap=cap)

    def _norm_clause(text: str) -> str:
        return _re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", text or "")

    def _pids_for_clause(snippet: str, *, cap: int = 6) -> str:
        key = _norm_clause(snippet)
        if len(key) < 4:
            return ""
        hits = [idx for idx, para in enumerate(paragraphs, 1) if key in _norm_clause(para)]
        return _fmt_pids(hits, cap=cap)

    hints: list[str] = []
    for item in items[:limit]:
        code = str(getattr(item, "code", "") or "")
        msg = str(getattr(item, "message", "") or "")
        if code == "template_phrase":
            hits = [str(x) for x in TEMPLATE_PATTERN.findall(body or "") if str(x).strip()]
            top = Counter(hits).most_common(6)
            if top:
                terms = [word for word, _ in top]
                msg += "；命中：" + "、".join(
                    f"{word}×{count}" if count > 1 else word for word, count in top
                ) + _pids_for_terms(terms)
        elif code == "flavor_per_500":
            hits = [str(x) for x in FLAVOR_PATTERN.findall(body or "") if str(x).strip()]
            top = Counter(hits).most_common(8)
            if top:
                terms = [word for word, _ in top]
                msg += "；命中：" + "、".join(
                    f"{word}×{count}" if count > 1 else word for word, count in top
                ) + _pids_for_terms(terms, cap=8)
        elif code == "simile":
            similes = [
                s.strip() for s in split_sentences(body or "")
                if _SIMILE_RE.search(s)
            ]
            if similes:
                compact_len = len(_re.sub(r"\s+", "", body or ""))
                max_keep = max(1, round(compact_len * 2.0 / 1000))
                pids = _pids_for_regex(_SIMILE_RE, cap=10)
                msg += (
                    f"；全章约 {len(similes)} 处{pids}，需降到最多约 {max_keep} 处；"
                    "请把下列句子的明喻改成直写（保留原意，不要只删『像』字）："
                    + " / ".join(s[:70] for s in similes[:10])
                )
        elif code == "even":
            hits = _unique([str(x) for x in EVEN_PATTERN.findall(body or "")])
            if hits:
                msg += (
                    "；命中：" + "、".join(hits) + _pids_for_regex(EVEN_PATTERN)
                    + "。逐句删掉「连…都/也」强调壳，改回直接主谓句"
                )
        elif code == "that_start":
            starts = [
                (idx, m.group(0).strip())
                for idx, para in enumerate(paragraphs, 1)
                if (m := _re.match(r"^那[^。！？\n]{0,18}", para))
            ]
            if starts:
                shown = [f"[P{idx}]{txt}" for idx, txt in starts[:6]]
                msg += (
                    "；段首命中：" + " / ".join(shown)
                    + "。把段首「那…」改成具体人物/物件开头，或并进上一句"
                )
        elif code == "not_is":
            hits = _unique([str(x) for x in NOT_IS_PATTERN.findall(body or "")])
            if hits:
                msg += "；命中：" + "、".join(hits) + _pids_for_regex(NOT_IS_PATTERN) + "。改成直述动作或事实，不用「不是A是B」"
        elif code == "no_a_no_b":
            hits = _unique([str(x) for x in NO_NO_PATTERN.findall(body or "")])
            if hits:
                msg += "；命中：" + "、".join(hits) + _pids_for_regex(NO_NO_PATTERN) + "。删掉「没有A没有B」叠句，只留一个直接信息"
        elif code == "triple_enum":
            hits = _unique([str(x) for x in ENUM_PATTERN.findall(body or "")])
            if hits:
                msg += "；命中：" + " / ".join(h[:50] for h in hits) + _pids_for_regex(ENUM_PATTERN) + "。多项顿号并列改成动作或只留两项"
        elif code == "repeated_time_unit":
            units = _unique(_re.findall(r"'([^']+)'", msg), cap=6)
            if units:
                per_unit = [f"{unit}{_pids_for_terms([unit])}" for unit in units]
                msg += "；重复量词：" + "、".join(per_unit) + "。同一量词只保留必要处，其余换成具体动作或删掉"
        elif code == "repeat_sentence":
            clauses = _unique(_re.findall(r"「([^」]+)」", msg), cap=4)
            loc_parts = [f"「{c[:24]}」{_pids_for_clause(c)}" for c in clauses if _pids_for_clause(c)]
            if loc_parts:
                msg += "；定位：" + "、".join(loc_parts) + "。保留最贴合语境的一处，其余改写或删去复述"
        elif code == "event_restatement":
            clauses = _unique([c.rstrip("…") for c in _re.findall(r"「([^」]+)」", msg)], cap=2)
            pids = [
                idx for idx, para in enumerate(paragraphs, 1)
                if any(c and _norm_clause(c[:10]) in _norm_clause(para) for c in clauses)
            ]
            if pids:
                msg += f"；定位{_fmt_pids(pids, cap=4)}。只保留信息更完整的一处动作，删除或合并重复描述"
        elif code == "cross_chapter_repeat":
            snippet = msg.split("：", 1)[-1].strip() if "：" in msg else ""
            loc = _pids_for_clause(snippet[:18], cap=4)
            if loc:
                msg += f"；定位{loc}。改写该句表达，避免复读前文原句"
        elif code == "style_para_max" and paragraphs:
            ranked = sorted(
                ((len(_re.sub(r"\s+", "", para)), idx) for idx, para in enumerate(paragraphs, 1)),
                reverse=True,
            )
            pids = [idx for length, idx in ranked[:3] if length > 80] or [ranked[0][1]]
            msg += f"；定位{_fmt_pids(pids, cap=3)}。可在句末自然拆段，保持原意不删减核心事件"
        elif code == "style_sentence_max" and paragraphs:
            def _max_sent_len(p: str) -> int:
                return max((len(_re.sub(r"\s+", "", s)) for s in split_sentences(p)), default=0)

            ranked = sorted(((_max_sent_len(para), idx) for idx, para in enumerate(paragraphs, 1)), reverse=True)
            pids = [idx for length, idx in ranked[:2] if length > 100] or [ranked[0][1]]
            msg += f"；定位{_fmt_pids(pids, cap=2)}。把超长句拆成两三句短句，保留全部信息"
        hints.append(msg)
    return hints


_SIMILE_REWRITE_SYSTEM = """你是中文小说文字编辑。下面给出若干段落，每段含有明喻。请只改写其中的明喻表达。

硬规则：
- 保留段落中所有人物、动作、物件、信息、对白引号与说话人归属、视角与时态；
- 删除「像/好像/仿佛/如同/宛如/好似/犹如」等明喻，改成直接动作、物件、声音或直接判断；
- 段落大意与长度基本不变（约原段 60%-150%），不新增解释、情绪总结或新比喻，不合并/拆分段落；
- 只改含明喻的句子，其他句子原样保留；
- 只输出严格 JSON：{"paragraphs":[{"i":1,"text":"改写后的完整段落"}]}
"""


async def reduce_overdense_similes(cfg, body: str) -> tuple[str, int]:
    """比喻超标时的专用局部改写：只返回含明喻段落的改写版（段内保意保引号）。"""
    import re as _re

    from app.services.quality_metrics import TEMPLATE_PATTERN, _SIMILE_RE, split_sentences
    from app.services.text_model import complete_chat
    from app.utils.llm_json import parse_llm_json

    paragraphs = [p.strip() for p in _re.split(r"\n+", body or "") if p.strip()]
    targets = [(i, p) for i, p in enumerate(paragraphs) if _SIMILE_RE.search(p)]
    if not targets:
        return body, 0
    targets = targets[:18]
    listing = "\n\n".join(f"[P{idx}] {p}" for idx, (_, p) in enumerate(targets, 1))
    try:
        raw = await complete_chat(
            [
                {"role": "system", "content": _SIMILE_REWRITE_SYSTEM},
                {"role": "user", "content": listing},
            ],
            cfg,
            timeout=90,
            max_tokens=3200,
            disable_reasoning=True,
        )
        data = parse_llm_json(raw, expect=dict)
    except Exception as exc:  # noqa: BLE001 改写失败保留原稿
        logger.warning("比喻专用改写失败，保留原稿: %s", exc)
        return body, 0

    rewritten: dict[int, str] = {}
    for item in (data.get("paragraphs") if isinstance(data, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("i") or item.get("index") or 0)
        except (TypeError, ValueError):
            continue
        if not (1 <= number <= len(targets)):
            continue
        old = paragraphs[targets[number - 1][0]]
        new = str(item.get("text") or "").strip()
        if not new or new == old:
            continue
        if len(new) < len(old) * 0.55 or len(new) > len(old) * 1.6:
            continue
        if len(TEMPLATE_PATTERN.findall(new)) > len(TEMPLATE_PATTERN.findall(old)):
            continue
        if sum(1 for s in split_sentences(new) if _SIMILE_RE.search(s)) >= sum(
            1 for s in split_sentences(old) if _SIMILE_RE.search(s)
        ):
            continue
        rewritten[targets[number - 1][0]] = new

    if not rewritten:
        return body, 0
    new_paras = [rewritten.get(i, p) for i, p in enumerate(paragraphs)]
    new_body = "\n\n".join(new_paras)
    before_count = sum(1 for s in split_sentences(body) if _SIMILE_RE.search(s))
    after_count = sum(1 for s in split_sentences(new_body) if _SIMILE_RE.search(s))
    if after_count >= before_count:
        return body, 0
    return new_body, len(rewritten)


def _dialogue_ok(snapshot: ChapterQualitySnapshot) -> bool | None:
    for result in snapshot.contract_results:
        if result.item_id == "style_dialogue_ratio":
            return result.ok
    return None


def _build_replace_body(paragraphs: list[str], selected: dict[int, str]) -> str:
    from app.services.chapter_writer import _split_patch_paragraphs

    output: list[str] = []
    for index, paragraph in enumerate(paragraphs, 1):
        output.extend(_split_patch_paragraphs(selected.get(index, paragraph)))
    return "\n\n".join(output).strip()


def _metric_drop_score(before: ChapterQualitySnapshot, after: ChapterQualitySnapshot) -> float:
    b = before.metrics or {}
    a = after.metrics or {}
    drop = 0.0
    for key in (
        "template_count", "even", "that_start", "not_is", "no_a_no_b",
        "triple_enum", "repeated_time_count", "repeat_sentence",
        "event_restatement", "flavor_per_500", "simile_per_1000",
    ):
        bv = b.get(key)
        av = a.get(key)
        if isinstance(bv, (int, float)) and isinstance(av, (int, float)) and av < bv:
            drop += float(bv - av)
    return drop


def _salvage_polish_replace_ops(
    body: str,
    before: ChapterQualitySnapshot,
    replace_ops: tuple[tuple[int, str], ...],
    *,
    contract: Any,
    hero: str,
    target: int | None,
    previous_texts: list[str] | tuple[str, ...] | None,
    policy: QualityPolicy,
) -> tuple[str, ChapterQualitySnapshot, QualityDecision, int] | None:
    """整包微修被回归拒绝时，零额外 LLM 成本筛出干净的单段 replace 子集。

    仅接受无任何回归且完整通过 judge_style_polish 的组合；绝不放宽验收门禁。
    """
    from app.services.chapter_writer import _split_patch_paragraphs

    if not (2 <= len(replace_ops) <= 12):
        return None
    paragraphs = _split_patch_paragraphs(body)
    if not paragraphs:
        return None
    before_slop = objective_slop_items(before, ignore_hard=True)
    before_sev = _slop_severity(before, before_slop)
    before_dlg_ok = _dialogue_ok(before)

    helpful: list[tuple[tuple[int, float, float], int, str]] = []
    for pid, new_text in replace_ops:
        if not (1 <= pid <= len(paragraphs)) or new_text == paragraphs[pid - 1]:
            continue
        single_text = _build_replace_body(paragraphs, {pid: new_text})
        if not single_text:
            continue
        snap, _ = evaluate_with_continuity(
            single_text, contract=contract, hero=hero, previous_texts=previous_texts,
        )
        if snap.hard_count > before.hard_count:
            continue
        if _contract_regressions(before, snap) or _new_failure_codes(before, snap):
            continue
        snap_slop = objective_slop_items(snap, ignore_hard=True)
        slop_delta = len(before_slop) - len(snap_slop)
        sev_delta = before_sev - _slop_severity(snap, snap_slop)
        dlg_fixed = int(before_dlg_ok is False and _dialogue_ok(snap) is True)
        metric_drop = _metric_drop_score(before, snap)
        if slop_delta > 0 or sev_delta > 0.01 or dlg_fixed or metric_drop > 0.01:
            helpful.append(((slop_delta + dlg_fixed, sev_delta, metric_drop), pid, new_text))

    if not helpful:
        return None
    helpful.sort(key=lambda item: item[0], reverse=True)
    chosen: dict[int, str] = {}
    for _, pid, new_text in helpful:
        trial = dict(chosen)
        trial[pid] = new_text
        trial_text = _build_replace_body(paragraphs, trial)
        trial_snap, _ = evaluate_with_continuity(
            trial_text, contract=contract, hero=hero, previous_texts=previous_texts,
        )
        if trial_snap.hard_count > before.hard_count:
            continue
        if _contract_regressions(before, trial_snap) or _new_failure_codes(before, trial_snap):
            continue
        chosen[pid] = new_text

    if not chosen or len(chosen) == len(replace_ops):
        return None
    final_text = _build_replace_body(paragraphs, chosen)
    final_snap, _ = evaluate_with_continuity(
        final_text, contract=contract, hero=hero, previous_texts=previous_texts,
    )
    final_decision = judge_style_polish(
        before, final_snap, target_words=target, policy=policy,
    )
    if not final_decision.accepted:
        return None
    return final_text, final_snap, final_decision, len(chosen)


async def repair_chapter_once(
    cfg,
    body: str,
    before: ChapterQualitySnapshot,
    *,
    contract: Any,
    hero: str = "",
    target: int | None = None,
    chapter_title: str = "",
    chapter_summary: str = "",
    failures: list[str] | None = None,
    beats: str = "",
    style_note: str = "",
    style_profile: str = "",
    style_layer: str = "",
    style_baseline: str = "",
    continuity_context: str = "",
    author_request: str = "",
    previous_texts: list[str] | tuple[str, ...] | None = None,
    quote_prefer_corner: bool | None = None,
    policy: QualityPolicy | None = None,
    judge: str = "auto",
    underlength: bool | None = None,
    needed_words: int | None = None,
    extra_instruction: str = "",
    max_failures: int = 8,
    allow_append: bool = True,
) -> RepairOutcome:
    """生成一次修复候选并走统一验收；主链与直连质量门共用。"""
    from app.services.chapter_writer import expand_chapter_body, patch_chapter_body

    policy = policy or QualityPolicy.auto_chapter()
    if failures is None:
        failures = repairable_failures(before, limit=max_failures)
    current_words = count_draft_words(body)
    if underlength is None:
        underlength = bool(
            target
            and current_words < word_range_bounds(target)[0]
            and any(item.code == "length" for item in before.items)
        )
    if underlength and target and allow_append and not policy.allows_append(current_words, target):
        return RepairOutcome(
            body=body, snapshot=before, accepted=False, reason="gap-too-large",
            repair_kind="expand", repair_units=0, error="gap-too-large",
        )

    repair_kind = "expand" if underlength else "patch"
    repair_units = 0
    repair_error = ""
    candidate_text = body
    replace_ops: tuple[tuple[int, str], ...] = ()
    if underlength and target:
        # 补写模型倾向写到要求字数的约 1.8~2.5 倍；按缺口 0.5 倍要字数（见 expansion_ask_words）。
        needed_words = expansion_ask_words(current_words, target) or needed_words
    if (
        not underlength
        and judge == "polish"
        and any(getattr(item, "code", "") == "simile" for item in before.items)
    ):
        reduced, edits = await reduce_overdense_similes(cfg, body)
        if edits and reduced != body:
            cand_snapshot, _ = evaluate_with_continuity(
                reduced, contract=contract, hero=hero, previous_texts=previous_texts,
            )
            decision = judge_style_polish(
                before, cand_snapshot, target_words=target, policy=policy,
            )
            if decision.accepted:
                new_body, new_snapshot = finalize_accepted_repair(
                    reduced,
                    contract=contract,
                    hero=hero,
                    quote_prefer_corner=quote_prefer_corner,
                    previous_texts=previous_texts,
                )
                return RepairOutcome(
                    body=new_body,
                    snapshot=new_snapshot,
                    accepted=True,
                    reason=decision.reason,
                    repair_kind="simile",
                    repair_units=edits,
                    candidate_snapshot=cand_snapshot,
                    decision=decision,
                )
    if underlength:
        assert target is not None
        expansion = await expand_chapter_body(
            cfg,
            body,
            chapter_title=chapter_title,
            chapter_summary=chapter_summary,
            beats=beats,
            target_words=target,
            needed_words=needed_words or max(100, target - current_words),
            style_note=style_note,
            style_profile=style_profile,
            style_layer=style_layer,
            style_baseline=style_baseline,
            continuity_context=continuity_context,
            author_request=author_request,
        )
        repair_error = expansion.error
        candidate_text = expansion.text
        repair_units = expansion.added_words
    else:
        patch_style_layer = style_layer or style_profile or style_note
        patch = await patch_chapter_body(
            cfg,
            body,
            failures,
            chapter_title=chapter_title,
            style_baseline=style_baseline,
            target_words=target,
            style_layer=patch_style_layer,
            continuity_context=continuity_context,
            author_request=author_request,
            extra_instruction=extra_instruction,
            max_failures=max_failures,
        )
        repair_error = patch.error
        candidate_text = patch.text
        repair_units = patch.operations
        replace_ops = patch.replace_ops

    import re as _re

    if (
        repair_error
        or not candidate_text
        or candidate_text == body
        or _re.sub(r"\s+", "", candidate_text) == _re.sub(r"\s+", "", body)
    ):
        return RepairOutcome(
            body=body, snapshot=before, accepted=False,
            reason=repair_error or "no-change",
            repair_kind=repair_kind, repair_units=repair_units, error=repair_error,
            before_words=current_words, candidate_words=count_draft_words(candidate_text or body),
        )

    candidate_words = count_draft_words(candidate_text)
    candidate_snapshot, _ = evaluate_with_continuity(
        candidate_text, contract=contract, hero=hero, previous_texts=previous_texts,
    )
    if judge == "polish":
        decision = judge_style_polish(
            before, candidate_snapshot, target_words=target, policy=policy,
        )
    else:
        decision = judge_auto_repair(
            before, candidate_snapshot, target_words=target, policy=policy,
            allow_length_style_tradeoff=underlength,
        )
    if (
        not decision.accepted
        and judge == "polish"
        and not underlength
        and replace_ops
        and decision.reason in {"quality-regressed", "slop-not-reduced", "no-improvement"}
    ):
        salvaged = _salvage_polish_replace_ops(
            body,
            before,
            replace_ops,
            contract=contract,
            hero=hero,
            target=target,
            previous_texts=previous_texts,
            policy=policy,
        )
        if salvaged is not None:
            salvaged_text, salvaged_snap, salvaged_decision, salvaged_units = salvaged
            logger.info(
                "修复候选[patch-subset] judge=%s 整包被拒=%s(回归=%s) 筛出=%d/%d段 原=%d字 候选=%d字 保段=%.0f%%",
                judge, decision.reason, ",".join(decision.regressions[:6]) or "-",
                salvaged_units, len(replace_ops), current_words,
                count_draft_words(salvaged_text), salvaged_decision.preserved_ratio * 100,
            )
            new_body, new_snapshot = finalize_accepted_repair(
                salvaged_text,
                contract=contract,
                hero=hero,
                quote_prefer_corner=quote_prefer_corner,
                previous_texts=previous_texts,
            )
            return RepairOutcome(
                body=new_body,
                snapshot=new_snapshot,
                accepted=True,
                reason=salvaged_decision.reason,
                repair_kind="patch-subset",
                repair_units=salvaged_units,
                candidate_snapshot=salvaged_snap,
                decision=salvaged_decision,
                before_words=current_words,
                candidate_words=count_draft_words(salvaged_text),
            )

    logger.info(
        "修复候选[%s/%s] 原=%d字 候选=%d字 决定=%s 接受=%s 保段=%.0f%% 漂移=%s 回归=%s 硬伤=%d 风格=%d",
        repair_kind, judge, current_words, candidate_words,
        decision.reason, decision.accepted,
        decision.preserved_ratio * 100,
        f"{decision.style_drift:.3f}" if decision.style_drift is not None else "-",
        ",".join(decision.regressions[:6]) or "-",
        candidate_snapshot.hard_count, len(candidate_snapshot.style_failed),
    )
    if not decision.accepted:
        return RepairOutcome(
            body=body, snapshot=before, accepted=False, reason=decision.reason,
            repair_kind=repair_kind, repair_units=repair_units,
            candidate_snapshot=candidate_snapshot, decision=decision,
            before_words=current_words, candidate_words=candidate_words,
        )

    new_body, new_snapshot = finalize_accepted_repair(
        candidate_text,
        contract=contract,
        hero=hero,
        quote_prefer_corner=quote_prefer_corner,
        previous_texts=previous_texts,
    )
    return RepairOutcome(
        body=new_body,
        snapshot=new_snapshot,
        accepted=True,
        reason=decision.reason,
        repair_kind=repair_kind,
        repair_units=repair_units,
        candidate_snapshot=candidate_snapshot,
        decision=decision,
        before_words=current_words,
        candidate_words=candidate_words,
    )
