"""检索工具：按需查作品记忆（角色 / 世界状态 / 正文 / 大纲）。"""
from __future__ import annotations

import re

from pydantic_ai import RunContext

from app.core.logging import get_logger

from .cache import _cache_epoch, _cache_get, _cache_set
from .deps import _ConvDeps
from .textutils import _html_to_text, _snippet_around, _sorted_children, _split_chapter_node

logger = get_logger("services.conversation_tools.retrieval")


async def _semantic_entities(ctx: RunContext[_ConvDeps], query: str, entity_type: str | None = None) -> str:
    """pgvector 语义检索实体。"""
    # 实体向量文档是全书聚合，first_chapter 过滤也挡不住后续状态泄漏。
    if ctx.deps.chapter_end is not None:
        return ""
    try:
        from src.services import embedding_service

        matches = await embedding_service.search_entities(
            str(ctx.deps.story_id), query, 3, entity_type
        )
        if not matches:
            return ""
        lines = [
            f"- {m['name']}（{m['type']}）：{m['document'][:120]}"
            for m in matches
        ]
        return "\n".join(lines)
    except Exception:
        return ""


async def _semantic_chapters(ctx: RunContext[_ConvDeps], query: str, n: int = 3) -> str:
    """pgvector 语义检索章节。"""
    try:
        from src.services import embedding_service

        matches = await embedding_service.search_chapters(
            str(ctx.deps.story_id), query, n, chapter_end=ctx.deps.chapter_end,
        )
        if not matches:
            return ""
        lines = [
            f"[第{m['chapter_num']}章] {m['document'][:180]}"
            for m in matches
        ]
        return "\n".join(lines)
    except Exception:
        return ""


async def search_character(ctx: RunContext[_ConvDeps], name: str = "") -> str:
    """查询角色：name 为空列出全部角色（名字+一句话简介）；传 name 返回该角色的性格、动机、当前状态和关系。

    使用场景：写新章节前确认角色名单（不传 name）、用户问某个角色的设定/动机/处境/关系时（传 name）。
    """
    epoch = _cache_epoch()
    if not name.strip():
        key = f"{ctx.deps.story_id}:characters:{ctx.deps.chapter_end}"
        hit = _cache_get(key)
        if hit is not None:
            return hit
        try:
            from app.services import ab_memory, memory_facts

            if ab_memory.memory_cut_enabled(ctx.deps.story_id):
                ab_memory.log_event(ctx.deps.story_id, "tool_search_character_cut", name="")
                return "作品记忆中还没有角色。"
            characters = await memory_facts.get_all_characters(ctx.deps.story_id, chapter_end=ctx.deps.chapter_end,
                verified_only=True)
            ab_memory.log_event(
                ctx.deps.story_id, "tool_search_character", chars=len(characters), name=""
            )
            if not characters:
                return "作品记忆中还没有角色。"
            lines = []
            for c in characters[:20]:
                cname = str(c.get("name") or "").strip()
                if not cname:
                    continue
                summary = str(c.get("summary") or "").strip()[:40]
                lines.append(f"- {cname}{('：' + summary) if summary else ''}")
            result = "\n".join(lines) if lines else "作品记忆中还没有角色。"
            _cache_set(key, result, epoch=epoch)
            return result
        except Exception as exc:
            logger.warning("search_character(名单) 失败: %s", exc)
            return "（图谱检索失败）"

    key = f"{ctx.deps.story_id}:character:{name.strip()}:{ctx.deps.chapter_end}"
    hit = _cache_get(key)
    if hit is not None:
        return hit
    try:
        from app.services import memory_facts

        characters = await memory_facts.get_all_characters(ctx.deps.story_id, chapter_end=ctx.deps.chapter_end,
            verified_only=True)
        requested = name.strip()
        match = next((c for c in characters if c.get("name") == requested), None)
        if match is None:
            partial = {c["name"]: c for c in characters if c.get("name")
                       and (requested in c["name"] or c["name"] in requested)}
            if len(partial) > 1:
                return f"角色「{requested}」匹配多个名字：{'、'.join(sorted(partial))}。请使用完整角色名核对，暂不采用任何人的档案。"
            match = next(iter(partial.values()), None)
        if not match:
            # 语义兜底（pgvector）：结构化名单没匹配到时按语义召回最近实体
            sem = await _semantic_entities(ctx, name, "person")
            if sem:
                return f"角色「{name}」未在在册名单中，但记忆里检索到相近实体：\n" + sem
            return f"作品记忆中未找到角色「{name}」。"
        profile = await memory_facts.get_character_profile(
            ctx.deps.story_id, match.get("name", name), chapter_end=ctx.deps.chapter_end,
            verified_only=True,
        )
        if not profile:
            return f"作品记忆中未找到角色「{name}」。"
        props = dict(profile.get("properties") or {})
        if not props.get("personality") or not props.get("motivation"):
            from app.core.database import SessionLocal
            from app.services.story_service import get_story_bible

            with SessionLocal() as db:
                bible = get_story_bible(db, ctx.deps.story_id) or {}
            cards = [bible.get("protagonist"), *(bible.get("supporting_cast") or [])]
            card = next((c for c in cards if isinstance(c, dict) and c.get("name") == match["name"]), {})
            for field in ("personality", "motivation"):
                value = card.get(field) or (card.get("desire") if field == "motivation" else None)
                if not props.get(field) and value:
                    props[field] = f"{str(value)[:200]}（人物卡设定，并非已发生事件）"
        lines = [
            f"角色：{profile.get('name', name)}",
            f"性格：{props.get('personality') or '未知'}",
            f"动机：{props.get('motivation') or '未知'}",
            f"当前状态：{props.get('current_state') or '未知'}",
        ]
        if profile.get("author_settings"):
            lines.insert(1, "作者全书永久设定（与旧记录冲突时优先，不可推断先后变化）：" +
                         "；".join(str(v) for v in profile["author_settings"])[:600])
        rels = profile.get("relationships") or []
        if rels:
            lines.append("关系：")
            for r in rels[:8]:
                lines.append(f"- {r.get('fact', '')[:150]}")
        result = "\n".join(lines)[:1500]
        _cache_set(key, result, epoch=epoch)
        return result
    except Exception as exc:
        logger.warning("search_character 失败: %s", exc)
        return "（图谱检索失败）"
def _render_outline_status(nodes: list[dict], chapters: list, statuses=None) -> str:
    """带章节号与已写/未写状态的大纲树（卷分组；大纲顺序=章节号）。

    chapters：按 chapter_number 升序的 Chapter 列表。大纲叶子顺序与章节号一一对应
    （apply_outline 创建顺序保证）；用户手动建章且无大纲时回退为平铺章节列表。
    """
    from shared.models.chapter import Chapter
    from shared.text_stats import count_content_words

    by_num = {c.chapter_number: c for c in chapters}
    lines: list[str] = []

    def status_of(ch: Chapter) -> str:
        if statuses and statuses.get(ch.chapter_number) == "draft":
            return "草稿待确认，不覆盖、不跳章"
        if statuses and statuses.get(ch.chapter_number) == "empty":
            return "未写"
        count = count_content_words(ch.novel_content)
        return f"已写{count}字" if count else "未写"

    if not nodes:
        return "\n".join(
            f"- 第{c.chapter_number}章《{c.title}》[{status_of(c)}]" for c in chapters
        )

    children = _sorted_children(nodes)
    idx = 0

    def render(pid: str | None, depth: int) -> None:
        nonlocal idx
        for n in children.get(pid, []):
            text = str(n.get("text") or "").strip()
            if not text:
                continue
            if children.get(n.get("id")):
                lines.append(f"{'  ' * depth}▍{text[:120]}")
                render(n.get("id"), depth + 1)
            else:
                idx += 1
                name, summary = _split_chapter_node(text)
                ch = by_num.get(idx)
                if ch is not None:
                    title = ch.title or name or f"第{idx}章"
                    lines.append(
                        f"{'  ' * depth}- 第{idx}章《{title}》[{status_of(ch)}]"
                        f"{('：' + summary[:60]) if summary else ''}"
                    )
                else:
                    lines.append(
                        f"{'  ' * depth}- 第{idx}章《{name or '未命名'}》[未建章节]"
                        f"{('：' + summary[:60]) if summary else ''}"
                    )

    render(None, 0)
    return "\n".join(lines)[:4000]


# ─── 写作工具：AI 通过工具把正文落库到作品 ───────────────────
_CHAPTER_TEXT_MAX = 6000


def _author_read_chapters(message: str) -> set[int]:
    """只认作者本轮直接读取命令中的章号，引用/例句不扩大当前章节边界。"""
    from app.services.novel_split_service import _cn_to_int

    message = re.sub(r"""```[\s\S]*?```|“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"]*"|'[^']*'""", "", message)
    chapter = r"第\s*[零一二三四五六七八九十百千\d]+\s*[章集]"
    commands = re.finditer(
        r"(?:^|[，,。；;\n])\s*(?:(?:请|帮我|先|再|完整|只读|不改)\s*)*"
        r"(?:读取|核对|核查|对照|比对|查阅|回看|检索|检查|自检|验收|复核)\s*(?:一下|完整)?\s*"
        rf"({chapter}(?:\s*(?:和|与|及|、|跟)\s*{chapter})*)",
        message,
    )
    return {
        number for command in commands
        for raw in re.findall(r"第\s*([零一二三四五六七八九十百千\d]+)\s*[章集]", command.group(1))
        if (number := _cn_to_int(raw)) is not None
    }


def _chapter_read_refusal(deps: _ConvDeps, chapter_number: int) -> str | None:
    if (
        deps.chapter_end is None or chapter_number <= deps.chapter_end
        or chapter_number in _author_read_chapters(deps.user_message)
        or chapter_number in deps.turn_committed_chapters
    ):
        return None
    return (
        f"第{chapter_number}章超出当前章节边界（第{deps.chapter_end}章）。"
        "请先切换当前章节，或由作者明确给出本轮要读取的章号。"
    )


async def search_chapter_content(
    ctx: RunContext[_ConvDeps],
    chapter_number: int | None = None,
    keyword: str = "",
    tail: bool = False,
) -> str:
    """获取章节正文（纯文本）。可指定章节号，或用关键词定位包含该词的一章。

    使用场景：用户问某章写了什么、某个情节/场景在哪一章、想回忆剧情细节时。
    **写章时不要逐章通读前文**：写章上下文里已带上一章结尾 + 人物状态锚点，
    需要细节时通常只读上一章（普通写作每轮上限 1 次）；作者明确要求
    跨章修稿时最多可读 4 次，纯只读核对最多 8 次；超过应分轮核对并说明未读范围。
    chapter_number：章节号（第N章），不填则用 keyword 搜索。
    keyword：正文关键词，命中章节后返回该章开头部分。
    tail：为 True 时返回该章「结尾」部分（续写前一章时用它看停在哪儿）。
    整章重写前须明确传 chapter_number、保持 keyword 为空且 tail=False；
    仅全文不超过 6000 字时返回正文版本回执，可传给 rewrite_chapter.base_version。
    片段、关键词和结尾检索不能作为整章覆盖的依据。
    """
    from .writing._guard import _turn_budget_refusal

    if chapter_number is not None:
        scope_refusal = _chapter_read_refusal(ctx.deps, chapter_number)
        if scope_refusal:
            return scope_refusal
    refusal = _turn_budget_refusal(ctx.deps, "read")
    if refusal:
        return refusal
    if chapter_number is not None:
        ctx.deps.chapter_read_receipts.pop((ctx.deps.story_id, chapter_number), None)
    try:
        from app.core.database import SessionLocal
        from shared.models.chapter import Chapter

        kw = keyword.strip()
        with SessionLocal() as db:
            query = db.query(Chapter).filter(Chapter.story_id == ctx.deps.story_id)
            if chapter_number is None and ctx.deps.chapter_end is not None:
                query = query.filter(Chapter.chapter_number <= ctx.deps.chapter_end)
            if chapter_number is not None:
                chapter = query.filter(Chapter.chapter_number == chapter_number).first()
                if not chapter:
                    return f"作品中没有第 {chapter_number} 章。"
                matches = [chapter]
            elif kw:
                chapters = query.order_by(Chapter.chapter_number).all()
                matches = [
                    c for c in chapters
                    if c.novel_content and kw in _html_to_text(c.novel_content)
                ]
                if not matches:
                    # 语义兜底（pgvector）：关键词没命中时按语义召回相关章节
                    sem = await _semantic_chapters(ctx, kw)
                    if sem:
                        return f"正文中没有包含「{kw}」的原文，但语义相近的章节如下：\n{sem}"
                    return f"正文中没有找到包含「{kw}」的章节。"
            elif tail:
                # 未指定章节号但要看结尾：取最新一章（章节号最大）的结尾
                chapters = query.order_by(Chapter.chapter_number.desc()).limit(1).all()
                if not chapters:
                    return "作品还没有章节。"
                matches = chapters
            else:
                return "请提供章节号或关键词。"

            lines = []
            for ch in matches[:3]:
                text = _html_to_text(ch.novel_content or "")
                title = ch.title or f"第{ch.chapter_number}章"
                # 只给明确章号、无关键词/结尾截断的全文读取颁发本轮重写回执。
                full_rewrite_read = (
                    chapter_number == ch.chapter_number
                    and not kw and not tail and len(text) <= _CHAPTER_TEXT_MAX
                )
                if full_rewrite_read:
                    ctx.deps.chapter_read_receipts[(ctx.deps.story_id, ch.chapter_number)] = (
                        ch.id, ch.content_version,
                    )
                if tail:
                    head = text[-_CHAPTER_TEXT_MAX:]
                    lines.append(f"## 第{ch.chapter_number}章 {title}（结尾部分）")
                elif kw and kw in text:
                    # 关键词命中：返回命中处前后文（而非章节开头），
                    # AI 能直接看到具体情节原文（如「彼得伪装」「情书」）
                    head = _snippet_around(text, kw, _CHAPTER_TEXT_MAX)
                    lines.append(f"## 第{ch.chapter_number}章 {title}")
                else:
                    head = text[: _CHAPTER_TEXT_MAX]
                    lines.append(f"## 第{ch.chapter_number}章 {title}")
                if full_rewrite_read:
                    lines.append(f"正文版本：{ch.content_version}（仅本轮整章重写可用）")
                lines.append(head)
                if len(text) > len(head):
                    lines.append("…（章节较长，以上为相关片段）")
                    if chapter_number == ch.chapter_number and not kw and not tail:
                        lines.append("此片段不可用于整章重写；请改用定向修订，避免覆盖未读正文。")
            return "\n\n".join(lines)[: _CHAPTER_TEXT_MAX * 3]
    except Exception as exc:
        logger.warning("search_chapter_content 失败: %s", exc)
        return "（章节正文检索失败）"
async def search_world_state(ctx: RunContext[_ConvDeps]) -> str:
    """查询作品世界状态三件套：未收束伏笔、活跃冲突、最近关键事件（时间线）。

    使用场景：写新章节前了解有哪些线要收、哪些矛盾在推进、剧情走到哪了；用户问伏笔/矛盾/最近剧情时。
    """
    epoch = _cache_epoch()
    key = f"{ctx.deps.story_id}:world_state:{ctx.deps.chapter_end}"
    hit = _cache_get(key)
    if hit is not None:
        return hit
    try:
        from app.services import ab_memory, memory_facts

        if ab_memory.memory_cut_enabled(ctx.deps.story_id):
            ab_memory.log_event(ctx.deps.story_id, "tool_search_world_cut")
            return "作品记忆中暂无可用的世界状态（可能还没有跑过记忆同步）。"
        world = await memory_facts.get_story_world_state(
            ctx.deps.story_id, chapter_end=ctx.deps.chapter_end, include_planned_foreshadowing=False,
            verified_only=True,
        )
        lines: list[str] = []
        pending = [
            f for f in (world.get("foreshadowing") or [])
            if str((f.get("attributes") or {}).get("status", "pending")) in ("pending", "待回收", "")
        ][:6]
        if pending:
            lines.append("未收束伏笔：")
            for f in pending:
                lines.append(f"- 「{f.get('name')}」{(f.get('summary') or '')[:80]}")
        conflicts = (world.get("conflicts") or [])[:4]
        if conflicts:
            lines.append("活跃冲突：")
            for c in conflicts:
                lines.append(f"- {(c.get('fact') or '')[:120]}")
        events = (world.get("recent_events") or [])[:6]
        if events:
            lines.append("最近关键事件（时间线）：")
            for e in events:
                lines.append(f"- {(e.get('fact') or '')[:120]}")
        if not lines:
            return "作品记忆中暂无可用的世界状态（可能还没有跑过记忆同步）。"
        result = "\n".join(lines)[:2000]
        _cache_set(key, result, epoch=epoch)
        return result
    except Exception as exc:
        logger.warning("search_world_state 失败: %s", exc)
        return "（图谱检索失败）"


# 章节正文检索单次返回的最大字符数（防止超出上下文窗口）
def _render_outline_tree(nodes: list[dict]) -> str:
    """大纲节点列表渲染为缩进文本树。"""
    children: dict[str | None, list[dict]] = {}
    for n in nodes:
        children.setdefault(n.get("parentId"), []).append(n)
    for group in children.values():
        group.sort(key=lambda n: (n.get("order") or 0, str(n.get("id"))))

    lines: list[str] = []

    def render(pid: str | None, depth: int) -> None:
        for n in children.get(pid, []):
            text = str(n.get("text") or "").strip()
            if not text:
                continue
            lines.append(f"{'  ' * depth}- {text[:120]}")
            render(n.get("id"), depth + 1)

    render(None, 0)
    return "\n".join(lines)[:4000]
async def get_story_outline(ctx: RunContext[_ConvDeps]) -> str:
    """读取作品大纲（含每章编号、章名、剧情概要、已写/未写状态）。

    使用场景：写新章节、续写前先读大纲对齐情节计划；判断接下来该写哪一章时。
    """
    # 规划和已写状态会由其他请求甚至其他 worker 更新；本次读库很轻，
    # 不能用进程内五分钟缓存把作者刚改的大纲继续报成旧版本。
    try:
        from app.core.database import SessionLocal
        from shared.models.chapter import Chapter
        from shared.models.story import Story
        from app.services.outline_service import parse_outline

        with SessionLocal() as db:
            story = db.get(Story, ctx.deps.story_id)
            if not story:
                return "作品不存在。"
            chapters = (
                db.query(Chapter)
                .filter(Chapter.story_id == ctx.deps.story_id)
                .order_by(Chapter.chapter_number)
                .all()
            )
            # 大纲来源：**plots 优先，plots 为空才回退蓝图**。
            #
            # 为什么不一律用蓝图：蓝图是「规划」，可能比实际正文超前或错位 ——
            # 实测《许三观卖血记》实际 29 章，蓝图却有 34 章（导入时把目录里的
            # 「自序/再版自序/韩文版自序…」也算成了章）。而 plots 与实际章节一致。
            #
            # 为什么需要回退：有些书 plots 是 NULL 而规划全在蓝图里 ——
            # 实测《长生医武诀》写了 35 章、蓝图 100 章规划，plots 却是 NULL，
            # 于是这个工具一直返回「这部作品还没有大纲」，AI 从来没用上过它。
            nodes = parse_outline(story.plots)
            if not nodes:
                from app.services.blueprint_service import (
                    get_story_blueprint,
                    outline_nodes_from_acts,
                )

                bp = get_story_blueprint(db, ctx.deps.story_id)
                if bp and bp.get("acts"):
                    nodes = outline_nodes_from_acts(bp)
            from app.services.chapter_status import chapter_statuses

            statuses = chapter_statuses(db, chapters)
            tree = _render_outline_status(nodes, chapters, statuses)
        if not tree:
            return "这部作品还没有大纲。"
        written = sum(v == "written" for v in statuses.values())
        # 总章数按大纲树的叶子（章）计，而不是 chapters 表行数——
        # 规划与实体分离后，未写的章不会在 chapters 表里建行，
        # 用行数会让 agent 误以为全书只有已写的几章。
        planned = _count_outline_leaves(nodes)
        total = max(planned, max((c.chapter_number for c in chapters), default=0))
        result = f"作品《{story.title}》的大纲（全书共 {total} 章，已写 {written} 章）：\n{tree}"
        unplanned = [c for c in chapters if c.chapter_number > planned]
        if planned and unplanned:
            labels = {"written": "有正文", "empty": "正文为空", "draft": "草稿待确认"}
            result += "\n已有但未纳入大纲的章节（实际章节仍可按作者指令写入）：\n" + "\n".join(
                f"- 第{c.chapter_number}章 {c.title or '未命名'} [{labels[statuses[c.chapter_number]]}]"
                for c in unplanned)
        return result
    except Exception as exc:
        logger.warning("get_story_outline 失败: %s", exc)
        return "（大纲读取失败）"


def _count_outline_leaves(nodes: list[dict]) -> int:
    """大纲树叶子数 = 章数（与 _render_outline_status 的叶子定义一致）。"""
    children = _sorted_children(nodes)
    return sum(1 for n in nodes if not children.get(n.get("id")))
