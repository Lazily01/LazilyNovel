"""商业验收：从读者视角判定爽感质量 + 文风漂移检查。"""
from __future__ import annotations
from app.exceptions import AppError, BadRequest, NotFound, UpstreamError

from app.core.database import SessionLocal
from shared.models.chapter import Chapter
from shared.models.story import Story

from pydantic_ai import RunContext

from app.core.logging import get_logger
from app.models.task_model import TASK_CHECK

from ..deps import _ConvDeps
from ..textutils import _html_to_text

logger = get_logger("services.conversation_tools.writing")

async def check_appeal(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
) -> str:
    """对第 N 章做商业验收（爽点/钩子/弃书风险），写完章后自检用。

    使用场景：write_chapter 写完一章后调用，把读者视角的质量判断报告给作者。
    顺带做文风漂移检查：若作品有作者样章提取的统计指纹，对比本章指纹，
    偏差过大时在报告末尾附加漂移警告。
    chapter_number：要验收的章节号（从 1 开始）。
    """
    from ._guard import _intent_refusal, _turn_budget_refusal
    from ..retrieval import _chapter_read_refusal

    scope_refusal = _chapter_read_refusal(ctx.deps, chapter_number)
    if scope_refusal:
        return scope_refusal
    intent = _intent_refusal(ctx.deps, "商业验收")
    if intent:
        return intent
    refusal = _turn_budget_refusal(ctx.deps, "check")
    if refusal:
        return refusal
    try:

        with SessionLocal() as db:
            chapter = (
                db.query(Chapter)
                .filter(
                    Chapter.story_id == ctx.deps.story_id,
                    Chapter.chapter_number == chapter_number,
                )
                .first()
            )
            story = db.get(Story, ctx.deps.story_id) if chapter else None
        if not chapter:
            raise NotFound(f"作品中没有第 {chapter_number} 章。")
        if not (chapter.novel_content or "").strip():
            return f"第{chapter_number}章还没有正文，无法验收。"

        cfg = ctx.deps.cfg_for(TASK_CHECK)
        if cfg is None:
            raise UpstreamError("写作引擎不可用：缺少模型配置")
        chapter_text = _html_to_text(chapter.novel_content or "")[:8000]

        from app.services.text_model import complete_chat

        report = await complete_chat(
            [
                {"role": "system", "content": _APPEAL_SYSTEM},
                {"role": "user", "content": f"请验收以下章节正文：\n\n{chapter_text}"},
            ],
            cfg,
            max_tokens=800,
            timeout=300,
        )
        report = (report or "").strip()

        # 文风漂移检查（作者样章统计指纹 vs 本章指纹，纯代码零成本）
        drift_warning = ""
        try:
            import json as _json
            constraint = _json.loads(story.style_constraint or "{}")
            base_fp = (constraint.get("style_profile") or {}).get("fingerprint") or {}
            if base_fp:
                from app.services.style_fingerprint import compute_fingerprint

                cur_fp = compute_fingerprint(chapter_text)
                bits = []
                base_avg = float(base_fp.get("avg_sentence_len") or 0)
                cur_avg = float(cur_fp.get("avg_sentence_len") or 0)
                if base_avg > 0 and abs(cur_avg - base_avg) / base_avg > 0.3:
                    bits.append(f"平均句长 {base_avg:.1f}→{cur_avg:.1f}")
                base_dlg = float(base_fp.get("dialogue_ratio") or 0)
                cur_dlg = float(cur_fp.get("dialogue_ratio") or 0)
                if base_dlg > 0.02 and abs(cur_dlg - base_dlg) > 0.3:
                    bits.append(f"对话占比 {base_dlg:.0%}→{cur_dlg:.0%}")
                if bits:
                    drift_warning = "⚠️ 文风漂移警告：与作者样章偏差较大（" + "；".join(bits) + "）"
        except Exception as exc:
            logger.warning("文风漂移检查失败: %s", exc)

        if not report:
            return "（商业验收没有返回内容）"
        return (report[:200] + (("\n" + drift_warning) if drift_warning else ""))[:400]
    except (RuntimeError, AppError):
        raise
    except Exception as exc:
        logger.warning("check_appeal 失败: %s", exc)
        raise BadRequest("商业验收失败") from exc


# ─── 作者反馈固化：一句人话 → 长期设定 ───────────────────


_APPEAL_SYSTEM = """你是资深网文编辑，从商业读者视角验收一章正文。只输出简明中文报告（不超过200字），严格按此格式：

爽点密度：{评价}
章末钩子：{评价}
打脸/反馈：{评价}
弃书风险：{低/中/高}
钩子强度评分：{1-10}/10
总评：{一句话}

不写正文、不给修改建议细节，只做验收判断。评价要具体到本章内容，不要空泛套话。"""
