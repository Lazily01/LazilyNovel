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
from ._guard import _turn_budget_refusal

logger = get_logger("services.conversation_tools.writing")

async def check_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
) -> str:
    """对第 N 章做一致性检查（写完章后自检用）。

    使用场景：write_chapter 写完一章后必须调用本工具自检，并把发现的问题如实报告给作者。
    检查内容：与全书记忆（角色/设定/伏笔/时间线）对照 + 正文内部逻辑自洽（时间/物品状态/因果/信息权限）。
    chapter_number：要检查的章节号（从 1 开始）。
    """
    from ._guard import _intent_refusal

    intent = _intent_refusal(ctx.deps, "一致性自检")
    if intent:
        return intent
    refusal = _turn_budget_refusal(ctx.deps, "check")
    if refusal:
        return refusal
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

        world_state = await load_world_state(str(ctx.deps.story_id))
        findings = await check_chapter_consistency(chapter_text, world_state)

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
            total = len(findings) + len(mech_failures)
            with SessionLocal() as db:
                db.add(AnalysisResult(
                    story_id=ctx.deps.story_id,
                    chapter_id=chapter_id,
                    analysis_type="consistency",
                    summary=f"第{chapter_number}章发现 {total} 处问题（设定 {len(findings)} + 机械 {len(mech_failures)}）",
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
        if findings:
            lines.append(f"第{chapter_number}章发现 {len(findings)} 处疑似矛盾：")
            for f in findings[:8]:
                sev = {"high": "严重", "medium": "中", "low": "轻"}.get(
                    str(f.get("severity")), "中"
                )
                sentence = str(f.get("sentence") or "")[:60]
                issue = str(f.get("issue") or "")[:80]
                lines.append(f"- [{sev}] {sentence}{('：' + issue) if issue else ''}")
        if mech_failures:
            lines.append(f"机械指标未通过 {len(mech_failures)} 项（AI 味/代入感）：")
            for f in mech_failures[:10]:
                lines.append(f"- {f}")
        if not lines:
            return f"第{chapter_number}章自检通过：无逻辑矛盾，机械指标全部达标。"
        return "\n".join(lines)[:1800]
    except (RuntimeError, AppError):
        raise
    except Exception as exc:
        logger.warning("check_chapter 失败: %s", exc)
        raise RuntimeError("一致性检查失败") from exc


# ─── 商业验收：写完章后从读者视角判定爽感质量 ──────────────

