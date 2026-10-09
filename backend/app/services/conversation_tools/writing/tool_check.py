"""一致性检查：与全书记忆对照 + 机械质量指标。"""
from __future__ import annotations

from app.exceptions import AppError
from app.core.database import SessionLocal
from shared.models.chapter import Chapter
from app.models.analysis_result import AnalysisResult

from pydantic_ai import RunContext

from app.core.logging import get_logger

from ..anchors import _build_bible_anchor, _bible_word_count
from ..deps import _ConvDeps
from ._context import _prior_item_evidence, _world_rule_evidence
from ._guard import _turn_budget_refusal

logger = get_logger("services.conversation_tools.writing")

async def check_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
) -> str:
    """对第 N 章做一次独立一致性检查。

    使用场景：手工重写/修订正文后，或内置语义检查跳过/失败时核对入库稿；
    write_chapter 已对当前正文完成内置检查时无需重复调用。
    检查内容：与全书记忆（角色/设定/伏笔/时间线）对照 + 正文内部逻辑自洽（时间/物品状态/因果/信息权限）。
    chapter_number：要检查的章节号（从 1 开始）。
    """
    from ._guard import _intent_refusal
    from ..retrieval import _chapter_read_refusal

    scope_refusal = _chapter_read_refusal(ctx.deps, chapter_number)
    if scope_refusal:
        return scope_refusal
    try:
        import json as _json

        from app.core.analysis_engine import ensure_analysis_engine_importable

        ensure_analysis_engine_importable()
        from src.services.consistency_service import (
            check_chapter_consistency,
            load_world_state,
        )


        with SessionLocal() as db:
            chapter = (
                db.query(Chapter)
                .filter(
                    Chapter.story_id == ctx.deps.story_id,
                    Chapter.chapter_number == chapter_number,
                )
                .first()
            )
            if not chapter:
                raise RuntimeError(f"作品中没有第 {chapter_number} 章。")
            if not (chapter.novel_content or "").strip():
                return f"第{chapter_number}章还没有正文，无法检查。"
            chapter_text = chapter.novel_content
            chapter_id = chapter.id

        # 只有本轮 write_chapter 确实检查过“当前这份”正文，才拒绝重复自检。
        # rewrite/revise/manual save 后正文不同；或写章 Tier B 跳过/失败时，应允许
        # agent 在同轮用一次独立检查。次数仍受下方 check 预算限制。
        checked = getattr(ctx.deps, "turn_builtin_checked_content", {})
        if checked.get((ctx.deps.story_id, chapter_number)) == chapter_text:
            intent = _intent_refusal(ctx.deps, "一致性自检")
            if intent:
                return intent
        refusal = _turn_budget_refusal(ctx.deps, "check")
        if refusal:
            return refusal

        world_state = await load_world_state(
            str(ctx.deps.story_id), chapter_end=chapter_number - 1, focus_text=chapter_text,
        )
        world_state += await _prior_item_evidence(ctx.deps.story_id, chapter_number, chapter_text)
        world_state += _world_rule_evidence(ctx.deps.story_id)
        findings = await check_chapter_consistency(chapter_text, world_state)
        confirmed = [f for f in findings if f.get("status") == "confirmed"]
        uncertain = [f for f in findings if f.get("status") != "confirmed"]

        # 机械质量检查（确定性，零 LLM 成本）：感知密度/身体感官/AI 味模具句/字数
        from app.services.chapter_quality import check_chapter_quality

        hero, _bible_anchor = await _build_bible_anchor(ctx.deps.story_id, chapter_number)
        _metrics, mech_failures = check_chapter_quality(
            chapter_text,
            hero=hero,
            target=await _bible_word_count(ctx.deps.story_id),
        )

        # 结果落库（右侧栏「最近分析结果」可回溯）
        try:
            payload = [
                {k: str(v)[:300] for k, v in f.items()}
                for f in findings[:10]
            ]
            total = len(confirmed) + len(mech_failures)
            with SessionLocal() as db:
                db.add(AnalysisResult(
                    story_id=ctx.deps.story_id,
                    chapter_id=chapter_id,
                    analysis_type="consistency",
                    summary=(f"第{chapter_number}章确认 {total} 处问题"
                             f"（逻辑 {len(confirmed)} + 机械 {len(mech_failures)}；"
                             f"另有 {len(uncertain)} 处待核线索）"),
                    payload=_json.dumps(
                        {"logic": payload, "mechanical": mech_failures[:10]},
                        ensure_ascii=False,
                    ),
                    findings_count=total,
                ))
                db.commit()
        except Exception as exc:
            logger.warning("一致性结果落库失败: %s", exc)

        # 汇报：逻辑矛盾 + 机械指标，分开列
        lines: list[str] = []
        if confirmed:
            lines.append(f"第{chapter_number}章确认 {len(confirmed)} 处高置信矛盾（仍建议作者核对）：")
            for f in confirmed[:8]:
                sev = {"high": "严重", "medium": "中", "low": "轻"}.get(
                    str(f.get("severity")), "中"
                )
                sentence = str(f.get("sentence") or "")[:80]
                issue = str(f.get("issue") or "")[:160]
                evidence = str(f.get("evidence") or "")[:120]
                detail = f"- [{sev}] {sentence}{('：' + issue) if issue else ''}"
                lines.append(f"{detail}{('（依据：' + evidence + '）') if evidence else ''}")
            if len(confirmed) > 8:
                lines.append(f"- 另有 {len(confirmed) - 8} 项详见最近分析结果。")
        if uncertain:
            lines.append(f"另有 {len(uncertain)} 处模型线索不确定，未计入确认矛盾：")
            for f in uncertain[:5]:
                sentence = str(f.get("sentence") or "")[:80]
                note = str(f.get("verification_note") or f.get("issue") or "")[:140]
                lines.append(f"- {sentence}：{note}")
        if mech_failures:
            lines.append(f"机械指标未通过 {len(mech_failures)} 项（AI 味/代入感）：")
            for f in mech_failures[:10]:
                lines.append(f"- {f}")
        if not lines:
            return f"第{chapter_number}章本次自检未检出疑似矛盾，机械指标全部达标；模型检查不能保证没有遗漏。"
        report = "\n".join(lines)
        if len(report) > 4000:
            return report[:3940] + "\n…报告过长，完整结果见最近分析结果。"
        return report
    except (RuntimeError, AppError):
        raise
    except Exception as exc:
        logger.warning("check_chapter 失败: %s", exc)
        raise RuntimeError("一致性检查失败") from exc


# ─── 商业验收：写完章后从读者视角判定爽感质量 ──────────────
