"""写作工具：规划 / 写正文 / 落库 / 自检 / 验收 / 账本 + 写后同步。"""
from __future__ import annotations

import time as _time

from pydantic_ai import RunContext

from app.core.background import spawn
from app.core.logging import get_logger

from .anchors import (
    _build_bible_anchor,
    _build_cold_start_seed,
    _build_craft_anchor,
    _build_writing_anchors,
    _bible_platform,
    _bible_word_count,
)
from .cache import _BEATS_CACHE, _BEATS_TTL, _invalidate_story_cache
from .deps import _ConvDeps
from .retrieval import _render_outline_tree
from .textutils import ANCHOR_BUDGET, _content_to_html, _fit_budget_weighted, _html_to_text, _leaf_texts, _split_chapter_node

logger = get_logger("services.conversation_tools.writing")
async def _load_chapter_context(ctx: RunContext[_ConvDeps], chapter_number: int) -> dict:
    """加载写章/规划章所需的上下文：章名/概要/文风/前文结尾/四层锚点。"""
    from app.core.database import SessionLocal
    from app.models.chapter import Chapter
    from app.models.story import Story
    from app.services.outline_service import parse_outline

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
        story = db.get(Story, ctx.deps.story_id)
        # 大纲中该章的节点文本（叶子顺序=章节号）→ 章名 + 概要（可为空）
        leaf_texts = _leaf_texts(parse_outline(story.plots)) if story else []
        node_text = leaf_texts[chapter_number - 1] if len(leaf_texts) >= chapter_number else ""
        _, summary = _split_chapter_node(node_text)
        title = chapter.title or f"第{chapter_number}章"
        style_note = ""
        style_profile = ""
        genre = story.genre or ""
        audience = story.audience or ""
        if story.style_constraint:
            import json as _json
            try:
                constraint = _json.loads(story.style_constraint)
                style_note = str(constraint.get("tone") or "").strip()
                profile = constraint.get("style_profile") or {}
                style_profile = str(profile.get("recipe") or "").strip()
            except Exception:
                pass
        prev = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == ctx.deps.story_id,
                Chapter.chapter_number == chapter_number - 1,
            )
            .first()
        )
        prev_ending = _html_to_text(prev.novel_content or "")[-1500:] if prev else ""

    # 写前锚点：蓝图主菜 → 图谱配菜 → 圣经基线 → 材料 → 冷启动种子。
    # 配额化（互不挤占）：蓝图+图谱 65%（其中蓝图在前）、圣经 20%、材料 15%。
    anchor_parts: list[tuple[str, float]] = []
    protagonist_name, bible_anchor = await _build_bible_anchor(ctx.deps.story_id, chapter_number)
    craft_anchor = await _build_craft_anchor(ctx.deps.story_id, chapter_number)
    graph_anchor = await _build_writing_anchors(
        ctx.deps.story_id, summary, prev_ending, protagonist_name, chapter_number
    )
    if graph_anchor:
        anchor_parts.append((graph_anchor, 0.65))
    if bible_anchor:
        anchor_parts.append((bible_anchor, 0.20))
    if craft_anchor:
        anchor_parts.append((craft_anchor, 0.15))
    if not anchor_parts:
        cold = _build_cold_start_seed(story, chapter_number, leaf_texts)
        if cold:
            anchor_parts.append((cold, 1.0))
    anchors = _fit_budget_weighted(anchor_parts, ANCHOR_BUDGET)

    return {
        "story": story,
        "title": title,
        "summary": summary,
        "style_note": style_note,
        "style_profile": style_profile,
        "genre": genre,
        "audience": audience,
        "prev_ending": prev_ending,
        "protagonist_name": protagonist_name,
        "anchors": anchors,
        "leaf_texts": leaf_texts,
    }
async def update_character_trait(
    ctx: RunContext[_ConvDeps],
    character_name: str,
    trait_text: str,
) -> str:
    """把作者对角色的人设/说话习惯等反馈固化为长期设定（后续写章自动带上）。

    使用场景：作者说「这个角色说话太文绉绉了」「他不该这么冲动」时调用。
    写入 entity_override 层（override_type=author_trait），写作锚点注入时
    自动附在该角色的「作者设定」里，全程零 LLM 成本。
    character_name：角色名（需与作品内一致）。
    trait_text：作者对该角色的设定描述（如"说话文绉绉，爱引经据典"）。
    """
    try:
        import sys as _sys
        from pathlib import Path as _Path

        _root = _Path(__file__).resolve().parent.parent.parent / "analysis_engine"
        if str(_root) not in _sys.path:
            _sys.path.insert(0, str(_root))
        from src.db.entity_override_store import load_overrides, save_override

        name = character_name.strip()[:40]
        trait = trait_text.strip()[:300]
        if not name or not trait:
            raise RuntimeError("角色名与设定内容不能为空")

        novel_id = str(ctx.deps.story_id)
        existing = ""
        for o in await load_overrides(novel_id):
            if o.get("override_type") == "author_trait" and o.get("override_key") == name:
                existing = str((o.get("override_json") or {}).get("trait") or "").strip()
                break
        merged = (f"{existing}；{trait}" if existing else trait)[:500]
        await save_override(novel_id, "author_trait", name, {"trait": merged})
        _invalidate_story_cache(ctx.deps.story_id)
        return f"已记录作者设定：{name}——{trait[:80]}（后续写作会遵守）"
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("update_character_trait 失败: %s", exc)
        raise RuntimeError("作者设定固化失败") from exc
def _snapshot_revision(db, chapter_id: int, novel_content: str | None, plain_text: str) -> None:
    """为覆盖/追加前的旧内容直接插入一条版本快照（不走自动保存的限频）。

    旧内容为空也建快照：撤销后能恢复到空章节（否则撤销对空章追加会静默失效）。
    """
    from app.models.chapter_revision import ChapterRevision

    db.add(ChapterRevision(
        chapter_id=chapter_id,
        novel_content=novel_content,
        word_count=len((plain_text or "").replace(" ", "").replace("\n", "")),
    ))
async def _finish_write(ctx: RunContext[_ConvDeps], result: str) -> str:
    """写工具收尾：清缓存 + 附「作品状态速查」，三个落库工具共用。"""
    _invalidate_story_cache(ctx.deps.story_id)
    precheck = await _write_precheck(ctx)
    if precheck:
        result += "\n\n" + precheck[:1200]
    return result
async def append_to_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    content: str,
) -> str:
    """把正文追加到指定章节的末尾。

    使用场景：作者要求续写/补写某一章（不是开新章）时。
    chapter_number：目标章节号（从 1 开始）。
    content：要追加的正文（纯文本）。
    """
    content = (content or "").strip()
    if not content:
        raise RuntimeError("正文为空，未写入。")
    try:
        from app.core.database import SessionLocal
        from app.models.chapter import Chapter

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
            existing = (chapter.novel_content or "").rstrip()
            # 追加前快照旧内容（直接插入，不受自动保存限频过滤），支持撤销
            _snapshot_revision(db, chapter.id, chapter.novel_content, _html_to_text(existing))
            addition = _content_to_html(content)
            chapter.novel_content = existing + addition if existing else addition
            if not chapter.content_source:
                chapter.content_source = "chat"
            db.commit()
            result = f"已追加到第{chapter_number}章（本次新增 {len(content)} 字）。"
        return await _finish_write(ctx, result)
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("append_to_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc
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
    try:
        from app.core.database import SessionLocal
        from app.models.chapter import Chapter
        from app.models.story import Story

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
            raise RuntimeError(f"作品中没有第 {chapter_number} 章。")
        if not (chapter.novel_content or "").strip():
            return f"第{chapter_number}章还没有正文，无法验收。"

        cfg = ctx.deps.cfg
        if cfg is None:
            raise RuntimeError("写作引擎不可用：缺少模型配置")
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
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("check_appeal 失败: %s", exc)
        raise RuntimeError("商业验收失败") from exc


# ─── 作者反馈固化：一句人话 → 长期设定 ───────────────────
async def _get_or_generate_beats(
    ctx: RunContext[_ConvDeps],
    cfg,
    *,
    chapter_number: int,
    info: dict,
    guidance: str,
) -> str:
    """取节拍卡：plan_chapter 已规划过的直接复用缓存，否则现场生成。"""
    from app.services.chapter_writer import generate_chapter_beats

    key = (ctx.deps.story_id, chapter_number, (guidance or "").strip())
    item = _BEATS_CACHE.get(key)
    if item and _time.monotonic() - item[0] < _BEATS_TTL:
        return item[1]
    try:
        beats = await generate_chapter_beats(
            cfg,
            chapter_title=info["title"],
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            prev_ending=info["prev_ending"],
            guidance=guidance,
            genre=info["genre"],
            audience=info["audience"],
            anchors=info["anchors"],
        )
    except Exception as exc:
        logger.warning("节拍卡生成失败，降级直写: %s", exc)
        return ""
    if beats:
        _BEATS_CACHE[key] = (_time.monotonic(), beats)
    return beats
_APPEAL_SYSTEM = """你是资深网文编辑，从商业读者视角验收一章正文。只输出简明中文报告（不超过200字），严格按此格式：

爽点密度：{评价}
章末钩子：{评价}
打脸/反馈：{评价}
弃书风险：{低/中/高}
钩子强度评分：{1-10}/10
总评：{一句话}

不写正文、不给修改建议细节，只做验收判断。评价要具体到本章内容，不要空泛套话。"""
async def update_progress(
    ctx: RunContext[_ConvDeps],
    summary: str,
) -> str:
    """更新创作进度账本（长篇每5章后调用），追加写入创作材料 progress 文档。

    使用场景：每写完5章（第5、10、15…章），把这一组的进度追加进账本。
    账本是**追加生长**的（不是整体替换）：每次调用在文末追加一节，
    超过上限截掉最旧部分——对应 novel-writer 的连续性账本，长篇不崩的地基。
    summary 内容：已完成章数、最近剧情停点、人物状态（位置/伤势/资源/关系/
    已知信息）、能力状态（解锁/限制/代价）、伏笔账本（埋设/推进/回收）、
    续写入口（下一章标题/场景/必须承接的动作）。
    """
    summary = (summary or "").strip()
    if not summary:
        raise RuntimeError("进度内容不能为空")
    try:
        from app.core.database import SessionLocal
        from app.models.craft_doc import CraftDoc

        entry = f"## 进度更新\n{summary[:2500]}"
        with SessionLocal() as db:
            row = (
                db.query(CraftDoc)
                .filter(
                    CraftDoc.story_id == ctx.deps.story_id,
                    CraftDoc.kind == "progress",
                )
                .first()
            )
            if row:
                merged = ((row.content or "") + "\n\n" + entry).strip()
                # 账本上限：超出截掉最旧（保留最新），尾部是续写入口
                row.content = merged[-8000:] if len(merged) > 8000 else merged
            else:
                db.add(CraftDoc(
                    user_id=ctx.deps.user_id or 1,
                    story_id=ctx.deps.story_id,
                    kind="progress",
                    title="创作进度账本",
                    content=entry,
                ))
            db.commit()
        _invalidate_story_cache(ctx.deps.story_id)
        return f"已追加创作进度（本次 {len(entry)} 字），后续章节将按最新入口续写。"
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("update_progress 失败: %s", exc)
        raise RuntimeError("进度更新失败") from exc
async def plan_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    guidance: str = "",
) -> str:
    """为第 N 章现场规划节拍卡（写正文前调用，结合前文与设定，结果对作者可见）。

    使用场景：写某章前先规划本章怎么走（核心事件/情绪/章末钩子），作者看到规划后
    再调 write_chapter 写正文；write_chapter 会复用本次规划结果，不会重复生成。
    chapter_number：章节号（从 1 开始）。
    guidance：作者对本章的额外要求（可选）。
    """
    cfg = ctx.deps.cfg
    if cfg is None:
        raise RuntimeError("写作引擎不可用：缺少模型配置")
    info = await _load_chapter_context(ctx, chapter_number)
    beats = await _get_or_generate_beats(
        ctx, cfg,
        chapter_number=chapter_number,
        info=info,
        guidance=(guidance or "").strip(),
    )
    if not beats:
        return f"第{chapter_number}章《{info['title']}》节拍规划失败。"
    return f"第{chapter_number}章《{info['title']}》节拍规划：\n{beats}"
async def _write_precheck(ctx: RunContext[_ConvDeps]) -> str:
    """写入工具执行后的作品状态速查（大纲要点 + 角色名单）。

    附在工具返回值末尾进入模型上下文：正文生成时模型可能没提前查状态，
    这里兜底补齐，让模型在最终回复中核对一致性（不一致就明确指出）。
    图谱/DB 异常静默降级，绝不阻塞写入。
    """
    parts: list[str] = []
    try:
        from app.services import memory_facts

        characters = await memory_facts.get_all_characters(ctx.deps.story_id)
        names = [str(c.get("name") or "").strip() for c in characters if c.get("name")]
        if names:
            parts.append("角色名单：" + "、".join(names[:20]))
    except Exception:
        pass
    try:
        from app.core.database import SessionLocal
        from app.models.story import Story
        from app.services.outline_service import parse_outline

        with SessionLocal() as db:
            story = db.get(Story, ctx.deps.story_id)
            if story:
                tree = _render_outline_tree(parse_outline(story.plots))
                if tree:
                    parts.append(f"大纲要点：\n{tree[:600]}")
    except Exception:
        pass
    if not parts:
        return ""
    return (
        "【作品状态速查：请核对刚写的内容与以下设定是否一致，不一致请在回复中明确指出】\n"
        + "\n\n".join(parts)
    )
async def rewrite_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    content: str,
    title: str = "",
) -> str:
    """整体重写一个已有章节的正文（覆盖原内容，旧内容存入版本历史可恢复）。

    使用场景：作者要求修改/重写某一章时。重写前建议先用 search_chapter_content 读原文。
    chapter_number：目标章节号（从 1 开始）。
    content：重写后的完整章节正文（纯文本）。
    title：可选，新章节标题；不传则保留原标题。
    """
    content = (content or "").strip()
    if not content:
        raise RuntimeError("正文为空，未写入。")
    try:
        from app.core.database import SessionLocal
        from app.models.chapter import Chapter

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
            # 覆盖前快照旧内容，支持撤销
            _snapshot_revision(db, chapter.id, chapter.novel_content, _html_to_text(chapter.novel_content or ""))
            chapter.novel_content = _content_to_html(content)
            if (title or "").strip():
                chapter.title = title.strip()[:255]
            if not chapter.content_source:
                chapter.content_source = "chat"
            db.commit()
            result = f"已重写第{chapter_number}章《{chapter.title}》（{len(content)} 字）。"
        return await _finish_write(ctx, result)
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("rewrite_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


# 节拍卡缓存：plan_chapter 现场规划后 write_chapter 复用，避免双倍 LLM 成本
async def _sync_written_chapter(story_id: int, chapter_number: int) -> None:
    """写完后后台抽取该章事实进图谱（世界记忆联动，下一章锚点自动更新）。

    一致性检查不在这里跑：由对话 agent 显式调 check_chapter 工具完成
    （结果对作者可见，且不会重复花钱）。
    """
    try:
        from app.services import memory_facts

        await memory_facts.start_fact_extraction(
            story_id,
            chapter_start=chapter_number,
            chapter_end=chapter_number,
            force=False,
        )
    except Exception as exc:
        logger.debug("写后事实同步跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)
async def check_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
) -> str:
    """对第 N 章做一致性检查（写完章后自检用）。

    使用场景：write_chapter 写完一章后必须调用本工具自检，并把发现的问题如实报告给作者。
    检查内容：与全书记忆（角色/设定/伏笔/时间线）对照 + 正文内部逻辑自洽（时间/物品状态/因果/信息权限）。
    chapter_number：要检查的章节号（从 1 开始）。
    """
    try:
        import json as _json
        import sys as _sys
        from pathlib import Path as _Path

        _root = _Path(__file__).resolve().parent.parent.parent / "analysis_engine"
        if str(_root) not in _sys.path:
            _sys.path.insert(0, str(_root))
        from src.services.consistency_service import (
            check_chapter_consistency,
            load_world_state,
        )

        from app.core.database import SessionLocal
        from app.models.analysis_result import AnalysisResult
        from app.models.chapter import Chapter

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
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("check_chapter 失败: %s", exc)
        raise RuntimeError("一致性检查失败") from exc


# ─── 商业验收：写完章后从读者视角判定爽感质量 ──────────────
def _next_chapter_number(db, story_id: int) -> int:
    from app.models.chapter import Chapter

    row = (
        db.query(Chapter.chapter_number)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number.desc())
        .first()
    )
    return (row[0] + 1) if row else 1
async def create_chapter(
    ctx: RunContext[_ConvDeps],
    title: str,
    content: str,
) -> str:
    """新建一个章节并把正文写入作品。章节号自动接在现有章节之后。

    使用场景：作者要求写新章节 / 开新章 / 继续往下写时，AI 生成完正文后调用本工具落库。
    title：章节标题（不含「第N章」前缀，如「夜访墓园」）。
    content：完整章节正文（纯文本，可含换行分段）。
    """
    content = (content or "").strip()
    if not content:
        raise RuntimeError("正文为空，未创建章节。")
    try:
        from sqlalchemy.exc import IntegrityError, OperationalError

        from app.core.database import SessionLocal
        from app.models.chapter import Chapter
        from app.models.story import Story, Volume
        from app.services import story_service

        with SessionLocal() as db:
            story = db.get(Story, ctx.deps.story_id)
            if not story:
                raise RuntimeError("作品不存在，无法创建章节。")
            volume = (
                db.query(Volume)
                .filter(Volume.story_id == story.id)
                .order_by(Volume.volume_number)
                .first()
            )
            if not volume:
                volume = story_service.ensure_default_volume(
                    db, story.id, user_id=story.user_id
                )

            chapter: Chapter | None = None
            for _ in range(3):
                next_num = _next_chapter_number(db, story.id)
                chapter = Chapter(
                    user_id=ctx.deps.user_id,
                    story_id=story.id,
                    volume_id=volume.id,
                    chapter_number=next_num,
                    title=(title or "").strip()[:255] or f"第{next_num}章",
                    novel_content=_content_to_html(content),
                    content_source="chat",
                )
                db.add(chapter)
                try:
                    db.commit()
                    break
                except (IntegrityError, OperationalError) as exc:
                    db.rollback()
                    logger.warning("create_chapter 并发冲突，重试: %s", exc)
            else:
                raise RuntimeError("章节创建失败（编号冲突），请稍后重试。")
            db.refresh(chapter)
            result = (
                f"已创建第{chapter.chapter_number}章《{chapter.title}"
                f"》（{len(content)} 字）。"
            )
        return await _finish_write(ctx, result)
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("create_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc
def _commit_chapter_html(ctx: RunContext[_ConvDeps], chapter_number: int, html: str, unit: str = "章") -> None:
    """统一落盘：快照旧内容（空章也快照，撤销可恢复空）→ 写入 HTML → commit。"""
    from app.core.database import SessionLocal
    from app.models.chapter import Chapter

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
            raise RuntimeError(f"作品中没有第 {chapter_number} {unit}。")
        _snapshot_revision(
            db, chapter.id, chapter.novel_content,
            _html_to_text(chapter.novel_content or ""),
        )
        chapter.novel_content = html
        if not chapter.content_source:
            chapter.content_source = "chat"
        db.commit()


def _after_write_sync(ctx: RunContext[_ConvDeps], chapter_number: int, kind: str = "chapter") -> None:
    """统一写后联动：缓存失效 + 后台抽取该章事实进图谱（世界记忆联动）。"""
    _invalidate_story_cache(ctx.deps.story_id)
    if ctx.deps.auto_sync:
        spawn(
            _sync_written_chapter(ctx.deps.story_id, chapter_number),
            name=f"sync-written-{kind}-{chapter_number}",
        )


# ─── 文体策略：write_chapter 的编排骨架统一，差异只在「规划/生成/质检/修订」 ───

class _ProseMode:
    """小说文体（长篇/短篇）：节拍卡两段式 → 小说机械质量门 → 定向修订一次。"""

    unit = "章"

    def matches(self, story) -> bool:
        return story is None or (story.length_type or "long") != "script"

    async def write(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        title: str,
        guidance: str,
    ) -> str:
        from app.services.chapter_writer import stream_chapter_body
        from app.services.mode_rules import get_mode_rules, is_literary_platform

        platform = await _bible_platform(ctx.deps.story_id)

        # 两段式写作：先立节拍卡（时间/人物信息权限/道具状态/因果链锁定），
        # 再照着卡流式写正文——治"章内自相矛盾"的结构性方案。
        beats = await _get_or_generate_beats(
            ctx, cfg,
            chapter_number=chapter_number,
            info=info,
            guidance=guidance,
        )

        body = await stream_chapter_body(
            cfg,
            chapter_title=title,
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            style_profile=info["style_profile"],
            prev_ending=info["prev_ending"],
            guidance=guidance,
            genre=info["genre"],
            audience=info["audience"],
            anchors=info["anchors"],
            beats=beats,
            is_first_chapter=(chapter_number == 1),
            mode_rules=get_mode_rules(platform),
            literary=is_literary_platform(platform),
            target_words=await _bible_word_count(ctx.deps.story_id),
            on_chunk=ctx.deps.progress,
        )
        body = (body or "").strip()
        if len(body) < 200:
            raise RuntimeError("章节写作失败：生成内容过短")

        # 一稿机械自检（零成本）：软失败（模具句/感知不足/字数偏差）带意见修订一次，
        # 修订后失败项减少才采用——检查→修复闭环，而不是把 20 条规则堆进一稿 prompt。
        from app.services.chapter_quality import check_chapter_quality
        from app.services.chapter_writer import revise_chapter_body

        target = await _bible_word_count(ctx.deps.story_id)
        hero = info["protagonist_name"]
        # 定向修订上限：问题太多时一次定向修订修不干净（反馈越杂越写坏），
        # 超过上限改为在结果中如实报告，交给对话 agent 决定要不要重写。
        _REVISE_MAX_FAILURES = 6
        _m1, failures1 = check_chapter_quality(body, hero=hero, target=target)
        quality_note = ""
        if failures1:
            if len(failures1) <= _REVISE_MAX_FAILURES:
                revised = await revise_chapter_body(cfg, body, failures1, chapter_title=title)
                if revised != body:
                    _m2, failures2 = check_chapter_quality(revised, hero=hero, target=target)
                    if len(failures2) < len(failures1):
                        body = revised
                        quality_note = f"；机械自检 {len(failures1)} 处问题，修订后剩 {len(failures2)} 处"
            else:
                quality_note = f"；机械自检发现 {len(failures1)} 处问题（超出定向修订上限，未自动修）"

        # 连续性自检（零 LLM）：对照蓝图，本章该埋/该收的伏笔是否真的写了
        consistency_warnings: list[str] = []
        try:
            from app.core.database import SessionLocal
            from app.services import story_service
            from app.services.blueprint_service import check_chapter_consistency, check_chapter_story_adherence

            with SessionLocal() as _db:
                _bp = story_service.get_story_blueprint(_db, ctx.deps.story_id)
            if _bp:
                consistency_warnings = check_chapter_consistency(body, _bp, chapter_number)
                consistency_warnings += check_chapter_story_adherence(body, _bp, chapter_number)
        except Exception as exc:  # noqa: BLE001 自检失败不阻塞写作
            logger.debug("连续性自检跳过: %s", exc)
        if consistency_warnings:
            quality_note += f"；蓝图对照：{'；'.join(consistency_warnings[:3])}"

        _commit_chapter_html(ctx, chapter_number, _content_to_html(body), unit=self.unit)
        _after_write_sync(ctx, chapter_number, kind="chapter")
        return f"已写完第{chapter_number}{self.unit}《{title}》（{len(body)} 字{quality_note}）。"


class _ScriptMode:
    """短剧文体：五件套三栏 → 节拍流剧本题 → 剧本质量门 → 量化修复重试一次。"""

    unit = "集"

    def matches(self, story) -> bool:
        return story is not None and story.length_type == "script"

    async def write(
        self,
        ctx: RunContext[_ConvDeps],
        cfg,
        chapter_number: int,
        info: dict,
        title: str,
        guidance: str,
    ) -> str:
        from app.services.script_writer import (
            generate_episode_with_quality,
            load_script_outline,
        )

        from app.core.database import SessionLocal

        with SessionLocal() as db:
            outline = load_script_outline(db, ctx.deps.story_id)
        if outline is None:
            raise RuntimeError("该短剧还没有骨架五件套，请先在「新建短剧」里生成大纲")
        if outline.get("pending"):
            raise RuntimeError("短剧骨架尚未生成完成，请先重新生成大纲")

        # ── 写前记忆锚点（与小说同源）：图谱角色规范名/未收伏笔/活跃冲突 + 前集结尾，
        #    防后集忘记前情（人设漂移/伏笔断线/细节对不上）。零 LLM 成本，空则静默。
        from .anchors import _build_writing_anchors

        ep_items = outline.get("episodes") or []
        ep_current = ep_items[chapter_number - 1] if 0 < chapter_number <= len(ep_items) else {}
        lead_names = [
            str(c.get("name") or "").strip()
            for c in (outline.get("characters") or [])
            if c.get("tier") == "lead" and str(c.get("name") or "").strip()
        ]
        prev_ending = ""
        if chapter_number > 1:
            from app.models.chapter import Chapter

            with SessionLocal() as db:
                prev = (
                    db.query(Chapter)
                    .filter(
                        Chapter.story_id == ctx.deps.story_id,
                        Chapter.chapter_number == chapter_number - 1,
                    )
                    .first()
                )
                if prev:
                    prev_ending = _html_to_text(prev.novel_content or "")[-600:]
        anchors = await _build_writing_anchors(
            ctx.deps.story_id,
            str(ep_current.get("synopsis") or ""),
            prev_ending,
            lead_names[0] if lead_names else "",
            chapter_number,
        )

        def on_delta(delta: str) -> None:
            if ctx.deps.progress:
                ctx.deps.progress(delta)

        try:
            body, report, revised = await generate_episode_with_quality(
                cfg, outline, chapter_number, guidance, on_delta=on_delta, anchors=anchors,
            )
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

        body = (body or "").strip()
        if len(body) < 60:
            raise RuntimeError("短剧写作失败：生成内容过短")

        gates = report.get("gates") or []
        passed = [g for g in gates if g.get("ok")]
        if len(passed) == len(gates) and gates:
            gate_note = f"；剧本质量门 {len(gates)}/{len(gates)} 通过"
        else:
            fails = [g for g in gates if not g.get("ok")]
            detail = "；".join(f"{g.get('name')}：{g.get('detail') or '不满足'}" for g in fails[:4])
            gate_note = f"；剧本质量门 {len(passed)}/{len(gates)} 通过（未过：{detail}），需要可让我重写本集"
        if revised:
            gate_note = "；初稿未过质量门，已自动定向修订一次" + gate_note

        _commit_chapter_html(ctx, chapter_number, _content_to_html(body), unit=self.unit)
        _after_write_sync(ctx, chapter_number, kind="episode")
        return f"已写完第{chapter_number}{self.unit}《{title}》（{len(body)} 字{gate_note}）。"


_WRITE_MODES = (_ProseMode(), _ScriptMode())


def _mode_for(story) -> _ProseMode | _ScriptMode:
    for mode in _WRITE_MODES:
        if mode.matches(story):
            return mode
    return _WRITE_MODES[0]


async def write_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    guidance: str = "",
) -> str:
    """用专业写作引擎撰写第 N 章正文并写入该章（填充已有章节，质量最佳）。

    按作品类型自动选文体：短剧作品（length_type=script）写节拍流剧本题
    并过剧本质量门；长篇/短篇小说写小说体（节拍卡两段式 + 小说质量门）。
    使用场景：作者要求写/填充某一章正文时（新书自动生成、按大纲写第N章、
    整体重写某一章）。chapter_number：目标章节号（从 1 开始）。
    guidance：作者对本章的额外要求（可选，如"多写打斗场面""用男主视角"）。
    """
    try:
        cfg = ctx.deps.cfg
        if cfg is None:
            raise RuntimeError("写作引擎不可用：缺少模型配置")

        info = await _load_chapter_context(ctx, chapter_number)
        story = info.get("story")
        mode = _mode_for(story)
        return await mode.write(
            ctx, cfg, chapter_number, info, info["title"], (guidance or "").strip(),
        )
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("write_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc
