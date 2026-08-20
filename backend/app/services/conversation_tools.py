"""AI 对话的工具集：检索（按需查作品记忆）+ 写作（把正文落库到作品）。

检索类工具带进程内 TTL 缓存（5 分钟），剧情变更（章节写入/重写）时主动失效；
写作类工具执行时自动附「作品状态速查」（大纲要点 + 角色名单），供模型核对
刚写的内容与设定是否一致，不一致时在回复中纠偏。
"""
from __future__ import annotations

import asyncio
import re
import time as _time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic_ai import RunContext

from app.core.logging import get_logger

if TYPE_CHECKING:
    from app.services.text_model import TextModelConfig

logger = get_logger("services.conversation_tools")


@dataclass
class _ConvDeps:
    """对话工具依赖：故事 ID + 作者 ID + 文本模型配置 + 写引擎流式进度回调。"""

    story_id: int
    user_id: int | None = None
    cfg: TextModelConfig | None = None
    progress: Callable[[str], None] | None = None
    # 写完后是否自动抽取该章事实进图谱（联动世界记忆，下一章锚点自动更新）
    auto_sync: bool = True


# ─── 跨轮查询缓存（进程内 TTL，写入时失效） ───────────────────
# 写作场景每轮续写都要重复查角色/大纲/前文；结果进上下文每次都消耗 token，
# 缓存能显著降低长会话开销。失效点只有写作工具（剧情变更即失效）。
_TOOL_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_TTL_SECONDS = 300
_CACHE_MAX_ENTRIES = 200

_CACHE_FAIL_MARKERS = ("（图谱检索失败）", "（图谱", "（大纲读取失败）")


def _cache_get(key: str) -> str | None:
    item = _TOOL_CACHE.get(key)
    if item is None:
        return None
    ts, val = item
    if _time.monotonic() - ts > _CACHE_TTL_SECONDS:
        _TOOL_CACHE.pop(key, None)
        return None
    return val


def _cache_set(key: str, val: str) -> None:
    if any(m in val for m in _CACHE_FAIL_MARKERS):
        return  # 失败/降级结果不缓存
    _TOOL_CACHE[key] = (_time.monotonic(), val)
    if len(_TOOL_CACHE) > _CACHE_MAX_ENTRIES:
        oldest = min(_TOOL_CACHE, key=lambda k: _TOOL_CACHE[k][0])
        _TOOL_CACHE.pop(oldest, None)


def _invalidate_story_cache(story_id: int) -> None:
    """剧情变更（章节创建/追加/重写）后，清空该故事的全部查询缓存与节拍缓存。"""
    prefix = f"{story_id}:"
    for key in [k for k in _TOOL_CACHE if k.startswith(prefix)]:
        _TOOL_CACHE.pop(key, None)
    for key in [k for k in _BEATS_CACHE if k[0] == story_id]:
        _BEATS_CACHE.pop(key, None)


# ─── 检索工具 ─────────────────────────────────────────


async def search_character(ctx: RunContext[_ConvDeps], name: str = "") -> str:
    """查询角色：name 为空列出全部角色（名字+一句话简介）；传 name 返回该角色的性格、动机、当前状态和关系。

    使用场景：写新章节前确认角色名单（不传 name）、用户问某个角色的设定/动机/处境/关系时（传 name）。
    """
    if not name.strip():
        key = f"{ctx.deps.story_id}:characters"
        hit = _cache_get(key)
        if hit is not None:
            return hit
        try:
            from app.services import memory_facts

            characters = await memory_facts.get_all_characters(ctx.deps.story_id)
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
            _cache_set(key, result)
            return result
        except Exception as exc:
            logger.warning("search_character(名单) 失败: %s", exc)
            return "（图谱检索失败）"

    key = f"{ctx.deps.story_id}:character:{name.strip()}"
    hit = _cache_get(key)
    if hit is not None:
        return hit
    try:
        from app.services import memory_facts

        characters = await memory_facts.get_all_characters(ctx.deps.story_id)
        match = None
        for c in characters:
            cname = c.get("name", "")
            if cname and (cname == name or name in cname or cname in name):
                match = c
                break
        if not match:
            return f"作品记忆中未找到角色「{name}」。"
        profile = await memory_facts.get_character_profile(ctx.deps.story_id, match.get("name", name))
        if not profile:
            return f"作品记忆中未找到角色「{name}」。"
        props = profile.get("properties", {}) or {}
        lines = [
            f"角色：{profile.get('name', name)}",
            f"性格：{props.get('personality') or '未知'}",
            f"动机：{props.get('motivation') or '未知'}",
            f"当前状态：{props.get('current_state') or '未知'}",
        ]
        rels = profile.get("relationships") or []
        if rels:
            lines.append("关系：")
            for r in rels[:8]:
                lines.append(f"- {r.get('fact', '')[:150]}")
        result = "\n".join(lines)[:1500]
        _cache_set(key, result)
        return result
    except Exception as exc:
        logger.warning("search_character 失败: %s", exc)
        return "（图谱检索失败）"


async def search_world_state(ctx: RunContext[_ConvDeps]) -> str:
    """查询作品世界状态三件套：未收束伏笔、活跃冲突、最近关键事件（时间线）。

    使用场景：写新章节前了解有哪些线要收、哪些矛盾在推进、剧情走到哪了；用户问伏笔/矛盾/最近剧情时。
    """
    key = f"{ctx.deps.story_id}:world_state"
    hit = _cache_get(key)
    if hit is not None:
        return hit
    try:
        from app.services import memory_facts

        world = await memory_facts.get_story_world_state(ctx.deps.story_id)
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
        _cache_set(key, result)
        return result
    except Exception as exc:
        logger.warning("search_world_state 失败: %s", exc)
        return "（图谱检索失败）"


# 章节正文检索单次返回的最大字符数（防止超出上下文窗口）
_CHAPTER_TEXT_MAX = 6000


async def search_chapter_content(
    ctx: RunContext[_ConvDeps],
    chapter_number: int | None = None,
    keyword: str = "",
    tail: bool = False,
) -> str:
    """获取章节正文（纯文本）。可指定章节号，或用关键词定位包含该词的一章。

    使用场景：用户问某章写了什么、某个情节/场景在哪一章、想回忆剧情细节时。
    chapter_number：章节号（第N章），不填则用 keyword 搜索。
    keyword：正文关键词，命中章节后返回该章开头部分。
    tail：为 True 时返回该章「结尾」部分（续写前一章时用它看停在哪儿）。
    """
    try:
        from app.core.database import SessionLocal
        from app.models.chapter import Chapter

        kw = keyword.strip()
        with SessionLocal() as db:
            query = db.query(Chapter).filter(Chapter.story_id == ctx.deps.story_id)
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
                lines.append(head)
                if len(text) > len(head):
                    lines.append("…（章节较长，以上为相关片段）")
            return "\n\n".join(lines)[: _CHAPTER_TEXT_MAX * 3]
    except Exception as exc:
        logger.warning("search_chapter_content 失败: %s", exc)
        return "（章节正文检索失败）"


def _snippet_around(text: str, keyword: str, max_chars: int) -> str:
    """返回关键词命中处前后文（关键词居中，前后各取一半）。"""
    pos = text.find(keyword)
    if pos < 0:
        return text[:max_chars]
    half = max_chars // 2
    start = max(0, pos - half)
    end = min(len(text), pos + len(keyword) + half)
    snippet = text[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{snippet}{suffix}"


def _html_to_text(html: str) -> str:
    """去掉 HTML 标签，转成纯文本。"""
    import re

    text = re.sub(r"<[^>]+>", "\n", html)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ─── 大纲 ────────────────────────────────────────────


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
    key = f"{ctx.deps.story_id}:outline"
    hit = _cache_get(key)
    if hit is not None:
        return hit
    try:
        from app.core.database import SessionLocal
        from app.models.chapter import Chapter
        from app.models.story import Story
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
            tree = _render_outline_status(parse_outline(story.plots), chapters)
        if not tree:
            return "这部作品还没有大纲。"
        written = sum(1 for c in chapters if (c.novel_content or "").strip())
        result = f"作品《{story.title}》的大纲（共 {len(chapters)} 章，已写 {written} 章）：\n{tree}"
        _cache_set(key, result)
        return result
    except Exception as exc:
        logger.warning("get_story_outline 失败: %s", exc)
        return "（大纲读取失败）"


def _sorted_children(nodes: list[dict]) -> dict[str | None, list[dict]]:
    """大纲节点按 parentId 分组并排序。"""
    children: dict[str | None, list[dict]] = {}
    for n in nodes:
        children.setdefault(n.get("parentId"), []).append(n)
    for group in children.values():
        group.sort(key=lambda n: (n.get("order") or 0, str(n.get("id"))))
    return children


def _leaf_texts(nodes: list[dict]) -> list[str]:
    """大纲树的叶子节点文本（按顺序）。叶子=章节节点（apply_outline 保证两级结构）。"""
    children = _sorted_children(nodes)
    out: list[str] = []

    def walk(pid: str | None) -> None:
        for n in children.get(pid, []):
            if children.get(n.get("id")):
                walk(n.get("id"))
            else:
                text = str(n.get("text") or "").strip()
                if text:
                    out.append(text)

    walk(None)
    return out


def _split_chapter_node(text: str) -> tuple[str, str]:
    """「章名：概要」→ (章名, 概要)；无冒号时概要为空。"""
    for sep in ("：", ":"):
        if sep in text:
            name, summary = text.split(sep, 1)
            return name.strip(), summary.strip()
    return text.strip(), ""


async def _build_bible_anchor(story_id: int, chapter_number: int | None = None) -> tuple[str, str]:
    """读取《故事圣经》（向导确认时生成的设定地基），渲染为写作锚点。

    角色出场纪律：每章只注入主角 + 核心冲突 + 世界观规则；
    配角与反派名单不注入（未登场角色不得提前出现在正文，尤其大反派）；
    伏笔计划只注入「本章要埋/要回收」的条目。
    返回 (锚点文本, 主角名)；圣经不存在时返回 ("", "")。
    """
    try:
        import json as _json

        from app.core.database import SessionLocal
        from app.models.analysis_result import AnalysisResult

        with SessionLocal() as db:
            row = (
                db.query(AnalysisResult)
                .filter(
                    AnalysisResult.story_id == story_id,
                    AnalysisResult.analysis_type == "story_bible",
                )
                .order_by(AnalysisResult.id.desc())
                .first()
            )
            if not row or not row.payload:
                return "", ""
            bible = _json.loads(row.payload)
        lines: list[str] = []
        protagonist_name = ""
        p = bible.get("protagonist") or {}
        if p.get("name"):
            protagonist_name = str(p["name"])[:40]
            bits = [protagonist_name]
            for k, label in (
                ("personality", "性格"),
                ("motivation", "动机"),
                ("starting_state", "开篇处境"),
                ("arc", "弧线"),
                ("fear", "恐惧"),
                ("desire", "渴望"),
                ("drive", "行为驱动"),
                ("speech", "说话"),
                ("mannerism", "小动作"),
                ("senses", "感知清单"),
            ):
                if p.get(k):
                    bits.append(f"{label}：{str(p[k])[:60]}")
            lines.append("主角·" + "，".join(bits))
        if bible.get("core_conflict"):
            lines.append(f"核心冲突：{str(bible['core_conflict'])[:120]}")
        for r in (bible.get("world_rules") or [])[:5]:
            if r:
                lines.append(f"世界观规则：{str(r)[:80]}")
        # 情绪代理人（爽点反馈专用，具名）
        agents = (bible.get("emotion_agents") or [])[:2]
        for a in agents:
            name = (a or {}).get("name")
            if not name:
                continue
            bits = [str(name)]
            if a.get("feedback"):
                bits.append(f"反馈功能：{str(a['feedback'])[:30]}")
            if a.get("habit"):
                bits.append(f"习惯：{str(a['habit'])[:40]}")
            lines.append("情绪代理人·" + "，".join(bits))
        # 伏笔只注入与本章相关的：本章埋设 或 本章回收
        if chapter_number is not None:
            for f in (bible.get("foreshadowing_plan") or []):
                seed = (f or {}).get("seed")
                if not seed:
                    continue
                # 章节号容错：LLM 可能输出字符串
                def _to_int(x):
                    try:
                        return int(x)
                    except (TypeError, ValueError):
                        return None
                setup = _to_int(f.get("setup_chapter") if f else None)
                payoff = _to_int(f.get("payoff_chapter") if f else None)
                if setup == chapter_number:
                    lines.append(
                        f"本章要埋的伏笔：「{str(seed)[:40]}」（后续约第{payoff}章回收："
                        f"{str(f.get('payoff') or '')[:40]}）"
                    )
                elif payoff == chapter_number:
                    lines.append(f"本章要回收的伏笔：「{str(seed)[:40]}」→ {str(f.get('payoff') or '')[:40]}")
        if not lines:
            return protagonist_name, ""
        return protagonist_name, "\n".join(f"- {ln}" for ln in lines)[:1500]
    except Exception as exc:
        logger.warning("圣经锚点构建失败 story=%s: %s", story_id, exc)
        return "", ""


def _extract_md_section(md: str, heading: str) -> str:
    """提取 Markdown 中某个「## 标题」段落（到下一个 ## 为止）。"""
    pattern = re.compile(rf"^##\s*{re.escape(heading)}.*$", re.MULTILINE)
    m = pattern.search(md)
    if not m:
        return ""
    start = m.start()
    next_m = re.compile(r"^##\s", re.MULTILINE).search(md, m.end())
    end = next_m.start() if next_m else len(md)
    return md[start:end].strip()


# 卷/章标题里的数字（阿拉伯 + 中文），生成材料时模型两种都会用
_VOL_HEAD_RE = re.compile(r"^##\s*第\s*[0-9一二三四五六七八九十百]+\s*卷", re.MULTILINE)


def _extract_volume_beats(beats: str, chapter_number: int) -> str:
    """从节拍表提取本章所属卷的卷级节拍（「## 第N卷/第一卷」section）。

    卷归属判定：本章 heading 之前最近的卷 heading。没有卷级结构时返回空串。
    """
    try:
        chapter_m = re.search(rf"^##\s*第\s*{chapter_number}\s*章", beats, re.MULTILINE)
        if not chapter_m:
            return ""
        vol_heads = list(_VOL_HEAD_RE.finditer(beats))
        vol = None
        for vm in vol_heads:
            if vm.start() < chapter_m.start():
                vol = vm
            else:
                break
        if vol is None:
            return ""
        end = None
        for vm in vol_heads:
            if vm.start() > vol.start():
                end = vm.start()
                break
        return beats[vol.start():end or len(beats)].strip()
    except Exception:
        return ""


def _fit_budget(parts: list[str], budget: int) -> str:
    """锚点预算总控：按优先级顺序拼接，超预算截断当前段并丢弃后续。

    调用方按「重要性从高到低」传入 parts；总上下文有上限，防止提示词
    随作品增长无限膨胀、稀释模型注意力。
    """
    out: list[str] = []
    used = 0
    for part in parts:
        remaining = budget - used
        if remaining <= 0:
            break
        if len(part) <= remaining:
            out.append(part)
            used += len(part)
        else:
            out.append(part[:remaining])
            used = budget
            break
    return "\n".join(out)


# 写前锚点总预算（字符）：四层按优先级竞争，防上下文膨胀
ANCHOR_BUDGET = 3600


async def _build_craft_anchor(story_id: int, chapter_number: int) -> str:
    """创作工作流的材料锚点（角色 DNA / 情绪节拍表 / 确认表），写前注入。

    角色出场纪律（与 bible 锚点一致）：
    - DNA 只注入「主角」段落——反派/配角档案不注入，避免未登场角色被提前写出；
    - 节拍表只注入「本章」段落，本章情绪曲线与章末钩子必须对齐；
    - 确认表（金手指等全书通用设定）保留。
    材料不存在时静默返回空串。
    """
    try:
        from app.core.database import SessionLocal
        from app.models.craft_doc import CraftDoc

        with SessionLocal() as db:
            rows = (
                db.query(CraftDoc)
                .filter(CraftDoc.story_id == story_id, CraftDoc.kind.in_(("dna", "beats", "confirmation", "progress")))
                .all()
            )
            docs = {r.kind: (r.content or "") for r in rows}
        parts: list[str] = []
        dna = docs.get("dna", "").strip()
        if dna:
            # 主角段落：标题形如「## 主角：张三」
            m = re.search(r"^##\s*主角[:：]?", dna, re.MULTILINE)
            if m:
                next_m = re.compile(r"^##\s", re.MULTILINE).search(dna, m.end())
                hero_section = dna[m.start():(next_m.start() if next_m else len(dna))].strip()
                if hero_section:
                    parts.append(f"【主角人设（本章严格执行，初始底色以图谱现状为准）】\n{hero_section[:900]}")
        beats = docs.get("beats", "").strip()
        if beats:
            # 卷级节拍在前（上层约束），章级在后（直接执行）
            vol_beats = _extract_volume_beats(beats, chapter_number)
            if vol_beats:
                parts.append(f"【本卷节拍（卷目标/对手/高潮，本章服务于它）】\n{vol_beats[:500]}")
            chapter_beats = _extract_md_section(beats, f"第{chapter_number}章")
            if not chapter_beats:
                chapter_beats = _extract_md_section(beats, f"第 {chapter_number} 章")
            if chapter_beats:
                parts.append(f"【本章节拍（情绪曲线与章末钩子必须对齐）】\n{chapter_beats[:900]}")
        progress = docs.get("progress", "").strip()
        if progress:
            # 账本式追加：尾部是最新进度（续写入口），锚点只取最新一段
            parts.append(
                f"【创作进度（人物状态/能力/伏笔账本/续写入口，照此续写不重复交代）】\n{progress[-600:]}"
            )
        conf = docs.get("confirmation", "").strip()
        if conf:
            parts.append(f"【故事规划确认表】\n{conf[:400]}")
        return "\n\n".join(parts)[:2600] if parts else ""
    except Exception as exc:
        logger.warning("创作材料锚点构建失败 story=%s: %s", story_id, exc)
        return ""


async def _bible_word_count(story_id: int) -> int | None:
    """从最新《故事圣经》取每章目标字数（向导选择时固化），无则 None。"""
    try:
        import json as _json

        from app.core.database import SessionLocal
        from app.models.analysis_result import AnalysisResult

        with SessionLocal() as db:
            row = (
                db.query(AnalysisResult)
                .filter(
                    AnalysisResult.story_id == story_id,
                    AnalysisResult.analysis_type == "story_bible",
                )
                .order_by(AnalysisResult.id.desc())
                .first()
            )
            if not row or not row.payload:
                return None
            bible = _json.loads(row.payload)
            wc = bible.get("word_count")
            return int(wc) if isinstance(wc, (int, float)) and wc > 0 else None
    except Exception:
        return None


async def _bible_platform(story_id: int) -> str:
    """从最新《故事圣经》取平台/赛道（决定商业/文学模式规则集），无则空串。"""
    try:
        import json as _json

        from app.core.database import SessionLocal
        from app.models.analysis_result import AnalysisResult

        with SessionLocal() as db:
            row = (
                db.query(AnalysisResult)
                .filter(
                    AnalysisResult.story_id == story_id,
                    AnalysisResult.analysis_type == "story_bible",
                )
                .order_by(AnalysisResult.id.desc())
                .first()
            )
            if not row or not row.payload:
                return ""
            bible = _json.loads(row.payload)
            return str(bible.get("platform") or "").strip()
    except Exception:
        return ""


async def _build_writing_anchors(
    story_id: int,
    summary: str,
    prev_ending: str,
    protagonist_name: str = "",
) -> str:
    """从世界观图谱聚合写作锚点（写前注入，防人设/设定越写越飘）。

    零 LLM 成本：全部是本地事实层读取（角色档案/未收伏笔/活跃冲突/近期事件）。
    角色出场纪律：只注入「本章概要/上一章结尾实际出现」的角色 + 主角；
    不再退化注入全角色名单——未登场角色（尤其大反派）不得提前出场。
    图谱为空或读取失败时静默返回空串，绝不阻塞写作。
    """
    try:
        from app.services import memory_facts

        world = await memory_facts.get_story_world_state(story_id)
        characters = world.get("characters") or []
        if not any([
            characters,
            world.get("foreshadowing"),
            world.get("conflicts"),
            world.get("recent_events"),
        ]):
            return ""

        lines: list[str] = []
        # 作者固化设定（update_character_trait 写入）：注入对应角色，作者反馈不丢失
        trait_map: dict[str, str] = {}
        try:
            import sys as _sys
            from pathlib import Path as _Path
            _root = _Path(__file__).resolve().parent.parent.parent / "analysis_engine"
            if str(_root) not in _sys.path:
                _sys.path.insert(0, str(_root))
            from src.db.entity_override_store import load_overrides

            for o in await load_overrides(str(story_id)):
                if o.get("override_type") == "author_trait":
                    k = str(o.get("override_key") or "").strip()
                    t = str((o.get("override_json") or {}).get("trait") or "").strip()
                    if k and t:
                        trait_map[k] = t
        except Exception:
            pass
        # 1. 角色锚：主角 + 本章概要/上一章结尾中实际出现的角色（最多 4 个）
        source = f"{summary}\n{prev_ending}"
        present = [
            c.get("name", "") for c in characters
            if len(c.get("name", "")) >= 2 and c.get("name") in source
        ][:4]
        # 主角不在匹配名单里时补到最前（每章都在场）
        if protagonist_name and protagonist_name not in present:
            present = [protagonist_name, *present][:4]
        for name in present:
            profile = await memory_facts.get_character_profile(story_id, name)
            if not profile:
                continue
            bits = [name]
            props = profile.get("properties", {}) or {}
            state = (props.get("current_state") or "").strip()
            if state:
                bits.append(f"现状：{state[:60]}")
            if name in trait_map:
                bits.append(f"作者设定：{trait_map[name][:80]}")
            rels = (profile.get("relationships") or [])[:4]
            if rels:
                bits.append(
                    "关系：" + "；".join((r.get("fact") or "")[:40] for r in rels if r.get("fact"))
                )
            lines.append("角色·" + "，".join(bits))
        # 2. 伏笔锚：未收束的前 4 条（最需要呼应的）
        pending = [
            f for f in (world.get("foreshadowing") or [])
            if str((f.get("attributes") or {}).get("status", "pending")) in ("pending", "待回收", "")
        ][:4]
        if pending:
            lines.append(
                "未收伏笔：" + "；".join(
                    f"「{f.get('name')}」（{(f.get('summary') or '')[:40]}）" for f in pending
                )
            )
        # 3. 冲突锚
        conflicts = (world.get("conflicts") or [])[:3]
        if conflicts:
            lines.append(
                "活跃冲突：" + "；".join((c.get("fact") or "")[:60] for c in conflicts)
            )
        # 4. 事件锚（时间线，防倒流）
        events = (world.get("recent_events") or [])[:5]
        if events:
            lines.append(
                "近期事件：" + "；".join((e.get("fact") or "")[:60] for e in events)
            )
        if not lines:
            return ""
        return "\n".join(f"- {ln}" for ln in lines)[:1500]
    except Exception as exc:
        logger.warning("写作锚点构建失败 story=%s: %s", story_id, exc)
        return ""


def _build_cold_start_seed(story, chapter_number: int, leaf_texts: list[str]) -> str:
    """冷启动世界观种子：图谱还未建（新书首章）时，用向导确认过的
    开篇概要 + 后续章节大纲锚定首章——概要就是第一份世界观。
    """
    lines: list[str] = []
    desc = (story.description or "").strip() if story else ""
    if desc:
        lines.append(f"全书开篇概要：{desc[:300]}")
    upcoming = [
        _split_chapter_node(t)
        for t in (leaf_texts or [])[chapter_number:chapter_number + 3]
    ]
    upcoming = [(n, s) for n, s in upcoming if n or s]
    if upcoming:
        lines.append(
            "后续章节方向（提前埋线，不要提前上演）："
            + "；".join(
                f"第{chapter_number + i + 1}章《{n}》{('：' + s[:40]) if s else ''}"
                for i, (n, s) in enumerate(upcoming)
            )
        )
    if not lines:
        return ""
    return "\n".join(f"- {ln}" for ln in lines)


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


def _render_outline_status(nodes: list[dict], chapters: list) -> str:
    """带章节号与已写/未写状态的大纲树（卷分组；大纲顺序=章节号）。

    chapters：按 chapter_number 升序的 Chapter 列表。大纲叶子顺序与章节号一一对应
    （apply_outline 创建顺序保证）；用户手动建章且无大纲时回退为平铺章节列表。
    """
    from app.models.chapter import Chapter

    by_num = {c.chapter_number: c for c in chapters}
    lines: list[str] = []

    def status_of(ch: Chapter) -> str:
        text = _html_to_text(ch.novel_content or "").strip() if ch.novel_content else ""
        return f"已写{len(text)}字" if text else "未写"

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


def _next_chapter_number(db, story_id: int) -> int:
    from app.models.chapter import Chapter

    row = (
        db.query(Chapter.chapter_number)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number.desc())
        .first()
    )
    return (row[0] + 1) if row else 1


def _content_to_html(content: str) -> str:
    """把 AI 生成的纯文本正文转成编辑器可识别的 HTML。

    全系统 novel_content 约定为 HTML（ProseMirror 渲染），编辑器段落样式为
    「首行缩进 2em」：每行（一句）一个 <p>，网文一句一行的排版，
    每行都有缩进；空行忽略。
    """
    import html as _html_lib

    lines = [ln.strip() for ln in content.split("\n") if ln.strip()]
    if not lines:
        return "<p></p>"
    return "".join(f"<p>{_html_lib.escape(ln)}</p>" for ln in lines)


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
        _invalidate_story_cache(ctx.deps.story_id)
        precheck = await _write_precheck(ctx)
        if precheck:
            result += "\n\n" + precheck[:1200]
        return result
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("create_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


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
        _invalidate_story_cache(ctx.deps.story_id)
        precheck = await _write_precheck(ctx)
        if precheck:
            result += "\n\n" + precheck[:1200]
        return result
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("append_to_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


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
        _invalidate_story_cache(ctx.deps.story_id)
        precheck = await _write_precheck(ctx)
        if precheck:
            result += "\n\n" + precheck[:1200]
        return result
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("rewrite_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


# 节拍卡缓存：plan_chapter 现场规划后 write_chapter 复用，避免双倍 LLM 成本
_BEATS_CACHE: dict[tuple[int, int], tuple[float, str]] = {}
_BEATS_TTL = 600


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

    # 写前锚点（四层地基）：圣经 → 创作材料 → 图谱 → 冷启动种子；按预算裁剪
    anchor_parts: list[str] = []
    protagonist_name, bible_anchor = await _build_bible_anchor(ctx.deps.story_id, chapter_number)
    if bible_anchor:
        anchor_parts.append(bible_anchor)
    craft_anchor = await _build_craft_anchor(ctx.deps.story_id, chapter_number)
    if craft_anchor:
        anchor_parts.append(craft_anchor)
    graph_anchor = await _build_writing_anchors(
        ctx.deps.story_id, summary, prev_ending, protagonist_name
    )
    if graph_anchor:
        anchor_parts.append(graph_anchor)
    if not anchor_parts:
        cold = _build_cold_start_seed(story, chapter_number, leaf_texts)
        if cold:
            anchor_parts.append(cold)
    anchors = _fit_budget(anchor_parts, ANCHOR_BUDGET)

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

    key = (ctx.deps.story_id, chapter_number)
    item = _BEATS_CACHE.get(key)
    if item and _time.monotonic() - item[0] < _BEATS_TTL:
        return item[1]
    try:
        beats = await generate_chapter_beats(
            cfg,
            chapter_title=info["title"],
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            style_profile=info["style_profile"],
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


async def write_chapter(
    ctx: RunContext[_ConvDeps],
    chapter_number: int,
    guidance: str = "",
) -> str:
    """用专业章节写作引擎撰写第 N 章正文并写入该章（填充已有章节，质量最佳）。

    使用场景：作者要求写/填充某一章正文时（新书自动生成、按大纲写第N章、
    整体重写某一章）。正文按现场规划的节拍卡 + 设定锚点生成，章名不变。
    chapter_number：目标章节号（从 1 开始）。
    guidance：作者对本章的额外要求（可选，如"多写打斗场面""用男主视角"）。
    """
    try:
        from app.core.database import SessionLocal
        from app.models.chapter import Chapter
        from app.services.chapter_writer import stream_chapter_body
        from app.services.mode_rules import get_mode_rules

        cfg = ctx.deps.cfg
        if cfg is None:
            raise RuntimeError("写作引擎不可用：缺少模型配置")

        info = await _load_chapter_context(ctx, chapter_number)
        title = info["title"]

        # 两段式写作：先立节拍卡（时间/人物信息权限/道具状态/因果链锁定），
        # 再照着卡流式写正文——治"章内自相矛盾"的结构性方案。
        beats = await _get_or_generate_beats(
            ctx, cfg,
            chapter_number=chapter_number,
            info=info,
            guidance=(guidance or "").strip(),
        )

        body = await stream_chapter_body(
            cfg,
            chapter_title=title,
            chapter_summary=info["summary"],
            style_note=info["style_note"],
            style_profile=info["style_profile"],
            prev_ending=info["prev_ending"],
            guidance=(guidance or "").strip(),
            genre=info["genre"],
            audience=info["audience"],
            anchors=info["anchors"],
            beats=beats,
            is_first_chapter=(chapter_number == 1),
            mode_rules=get_mode_rules(await _bible_platform(ctx.deps.story_id)),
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
        _m1, failures1 = check_chapter_quality(body, hero=hero, target=target)
        if failures1 and len(failures1) <= 6:
            revised = await revise_chapter_body(cfg, body, failures1, chapter_title=title)
            if revised != body:
                _m2, failures2 = check_chapter_quality(revised, hero=hero, target=target)
                if len(failures2) < len(failures1):
                    body = revised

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
            # 覆盖前快照旧内容（空章也快照，撤销可恢复空）
            _snapshot_revision(
                db, chapter.id, chapter.novel_content,
                _html_to_text(chapter.novel_content or ""),
            )
            chapter.novel_content = _content_to_html(body)
            if not chapter.content_source:
                chapter.content_source = "chat"
            db.commit()
        _invalidate_story_cache(ctx.deps.story_id)
        # 写后联动世界记忆：抽取本章事实进图谱 + LLM 一致性检查（后台，不阻塞）
        if ctx.deps.auto_sync:
            asyncio.create_task(
                _sync_written_chapter(ctx.deps.story_id, chapter_number)
            )
        return f"已写完第{chapter_number}章《{title}》（{len(body)} 字）。"
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("write_chapter 失败: %s", exc)
        raise RuntimeError("章节写入失败") from exc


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

_APPEAL_SYSTEM = """你是资深网文编辑，从商业读者视角验收一章正文。只输出简明中文报告（不超过200字），严格按此格式：

爽点密度：{评价}
章末钩子：{评价}
打脸/反馈：{评价}
弃书风险：{低/中/高}
钩子强度评分：{1-10}/10
总评：{一句话}

不写正文、不给修改建议细节，只做验收判断。评价要具体到本章内容，不要空泛套话。"""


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
            timeout=120,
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


CONVERSATION_TOOLS = [
    search_character,
    search_world_state,
    search_chapter_content,
    get_story_outline,
    plan_chapter,
    write_chapter,
    create_chapter,
    append_to_chapter,
    rewrite_chapter,
    check_chapter,
    check_appeal,
    update_character_trait,
    update_progress,
]
