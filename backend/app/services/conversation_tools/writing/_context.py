"""写章/规划上下文装载 + 写后状态速查。"""
from __future__ import annotations
from app.exceptions import NotFound

from app.core.database import SessionLocal
from shared.models.chapter import Chapter
from app.models.prompt_template import PromptTemplate
from shared.models.story import Story
from app.services.outline_service import parse_outline

from pydantic_ai import RunContext

from app.core.logging import get_logger

from ..anchors import (
    _bible_word_count,
    _build_bible_anchor,
    _build_cold_start_seed,
    _build_craft_anchor,
    _build_writing_anchors,
)
from ..deps import _ConvDeps
from ..retrieval import _render_outline_tree
from ..textutils import (
    _fit_budget_weighted,
    _html_to_text,
    _leaf_texts,
    _split_chapter_node,
    dynamic_anchor_budget,
)

logger = get_logger("services.conversation_tools.writing")

async def _load_chapter_context(ctx: RunContext[_ConvDeps], chapter_number: int) -> dict:
    """加载写章/规划章所需的上下文：章名/概要/文风/前文结尾/四层锚点/风格模板。"""

    with SessionLocal() as db:
        chapter = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == ctx.deps.story_id,
                Chapter.chapter_number == chapter_number,
            )
            .first()
        )
        story = db.get(Story, ctx.deps.story_id)
        if not story:
            raise NotFound("作品不存在。")
        # 风格层模板（prompt_templates）：作品选中的模板注入正文生成
        style_layer = ""
        if story.style_template_id:
            tpl = db.get(PromptTemplate, story.style_template_id)
            if tpl is not None:
                style_layer = (tpl.content or "").strip()
        # 大纲中该章的节点文本（叶子顺序=章节号）→ 章名 + 概要（可为空）
        leaf_texts = _leaf_texts(parse_outline(story.plots))
        node_text = leaf_texts[chapter_number - 1] if len(leaf_texts) >= chapter_number else ""
        node_name, summary = _split_chapter_node(node_text)
        # 大纲外新章（尚未创建）也允许规划：章名取自大纲节点，规划不依赖章节已存在
        title = (chapter.title if chapter else None) or node_name or f"第{chapter_number}章"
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
        # 文风基准（统计指纹）：没有就地从该书已有章节自动建一次。
        # 与 style_profile（LLM 写的自然语言配方）互补——配方说「怎么写」，
        # 指纹给「句长/对话密度/标点习惯」这些可核对的数。
        style_baseline = ""
        try:
            from app.services.style_baseline import baseline_for_prompt

            style_baseline = baseline_for_prompt(db, story)
        except Exception as exc:
            logger.warning("文风基准构建失败（不影响写作）: %s", exc)
        prev = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == ctx.deps.story_id,
                Chapter.chapter_number == chapter_number - 1,
            )
            .first()
        )
        prev_ending = _html_to_text(prev.novel_content or "")[-1500:] if prev else ""
        # 交付契约的数据源（零 LLM）：蓝图 + 圣经。审计发现很多要求「告诉了写手却不检查」
        # 或「检查了却没告诉」（钩子/禁止提前/出场纪律/视角），契约把两边统一成一份清单。
        from app.services import blueprint_service
        from app.services.story_service import get_story_bible

        bp = blueprint_service.get_story_blueprint(db, ctx.deps.story_id) or {}
        bible = get_story_bible(db, ctx.deps.story_id) or ""

    # 写前锚点：蓝图主菜 → 图谱配菜 → 圣经基线 → 材料 → 冷启动种子。
    # 配额化（互不挤占）：蓝图+图谱 65%（其中蓝图在前）、圣经 20%、材料 15%。
    anchor_parts: list[tuple[str, float]] = []
    protagonist_name, bible_anchor = await _build_bible_anchor(ctx.deps.story_id, chapter_number)
    craft_anchor = await _build_craft_anchor(ctx.deps.story_id, chapter_number)
    anchor_core, graph_anchor = await _build_writing_anchors(
        ctx.deps.story_id, summary, prev_ending, protagonist_name, chapter_number
    )
    # 两段各自配额（原合计 0.65 不变，所以蓝图/圣经/材料三档不受影响）：
    # 核心段（未收伏笔+活跃冲突）单独保底 —— 它排在图谱段内部时，
    # 满载情况下仍会被砍掉（2026-09-20 对抗审查 + 自测确认）。
    if anchor_core:
        anchor_parts.append((anchor_core, 0.15))
    if graph_anchor:
        anchor_parts.append((graph_anchor, 0.50))
    if bible_anchor:
        anchor_parts.append((bible_anchor, 0.20))
    if craft_anchor:
        anchor_parts.append((craft_anchor, 0.15))
    if not anchor_parts:
        cold = _build_cold_start_seed(story, chapter_number, leaf_texts)
        if cold:
            anchor_parts.append((cold, 1.0))
    # 动态预算：随章节进度温和扩容（3600 起、+4/章、4800 封顶），千章后期后排层不被整体截掉
    anchors = _fit_budget_weighted(anchor_parts, dynamic_anchor_budget(chapter_number))

    from app.services.chapter_contract import build_chapter_contract, key_chapter_numbers

    target_words = await _bible_word_count(ctx.deps.story_id)
    contract = build_chapter_contract(
        story_id=ctx.deps.story_id,
        chapter_number=chapter_number,
        bp=bp,
        bible=bible,
        story=story,
        target_words=target_words,
    )

    return {
        "story": story,
        "contract": contract,
        # 关键章（卷首/卷末）：Tier B 语义检查的触发依据之一，蓝图派生、零成本
        "key_chapters": key_chapter_numbers(bp),
        "target_words": target_words,
        "title": title,
        "summary": summary,
        "style_note": style_note,
        "style_profile": style_profile,
        "style_layer": style_layer,
        "style_baseline": style_baseline,
        "genre": genre,
        "audience": audience,
        "prev_ending": prev_ending,
        "protagonist_name": protagonist_name,
        "anchors": anchors,
        "leaf_texts": leaf_texts,
    }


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

