"""四层写作锚点（圣经 / 创作材料 / 图谱 / 冷启动）。"""
from __future__ import annotations

import re

from app.core.logging import get_logger

from .textutils import _extract_md_section, _extract_volume_beats, _split_chapter_node

logger = get_logger("services.conversation_tools.anchors")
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
            world.get("concepts"),
        ]):
            return ""

        lines: list[str] = []
        # 0. 世界观规则/核心冲突（建书种子 + 正文抽取的概念，图谱单一来源）
        concepts = world.get("concepts") or []
        rule_bits = [
            f"{c.get('name')}：{(c.get('definition') or '')[:80]}"
            for c in concepts
            if (c.get("definition") or "").strip()
        ]
        if rule_bits:
            lines.append("世界观设定：" + "；".join(rule_bits[:5]))
        # 1. 角色规范名清单（全书）：只给名字、不给剧情/关系，锁死名字防漂移。
        #    出场纪律仍由「本章在场角色」控制，这里只约束命名一致性。
        all_names = [
            str(c.get("name", "")).strip()
            for c in characters
            if len(str(c.get("name", "")).strip()) >= 2
        ][:20]
        if all_names:
            lines.append(
                "角色规范名（全书已有角色，正文出现时必须用规范名，"
                "禁止用「女孩/男人/老人」等泛称替代已命名角色；要引入新角色必须给出明确的新名字）："
                + "、".join(all_names)
            )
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
async def _load_bible(story_id: int) -> dict | None:
    """读最新《故事圣经》（AnalysisResult story_bible），无则 None。

    多个函数（word_count/platform/anchor）都读同一行，统一单点 + 避免重复 DB 查询。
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
                return None
            return _json.loads(row.payload)
    except Exception:
        return None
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
async def _build_bible_anchor(story_id: int, chapter_number: int | None = None) -> tuple[str, str]:
    """读《故事圣经》生成锚点（已收敛为「本章伏笔埋收」单一职责）。

    主角人设/情绪代理人 → 图谱种子（第0章）+ 角色DNA档案覆盖；
    核心冲突/世界观规则 → 图谱概念（graph anchor 注入）；
    圣经锚点只保留图谱没有的精确逻辑：按章过滤「本章要埋/要回收」的伏笔计划。
    返回 (锚点文本, 主角名)；圣经不存在时返回 ("", "")。
    """
    bible = await _load_bible(story_id)
    if not bible:
        return "", ""
    try:
        protagonist_name = ""
        p = bible.get("protagonist") or {}
        if p.get("name"):
            protagonist_name = str(p["name"])[:40]
        lines: list[str] = []
        # 伏笔只注入与本章相关的：本章埋设 或 本章回收
        if chapter_number is not None:
            for f in (bible.get("foreshadowing_plan") or []):
                seed = (f or {}).get("seed")
                if not seed:
                    continue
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
        return protagonist_name, "\n".join(f"- {ln}" for ln in lines)[:800]
    except Exception as exc:
        logger.warning("圣经锚点构建失败 story=%s: %s", story_id, exc)
        return "", ""


def _to_int(x) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


async def _bible_platform(story_id: int) -> str:
    """从最新《故事圣经》取平台/赛道（决定商业/文学模式规则集），无则空串。"""
    bible = await _load_bible(story_id)
    if not bible:
        return ""
    return str(bible.get("platform") or "").strip()
async def _bible_word_count(story_id: int) -> int | None:
    """从最新《故事圣经》取每章目标字数（向导选择时固化），无则 None。"""
    bible = await _load_bible(story_id)
    if not bible:
        return None
    wc = bible.get("word_count")
    return int(wc) if isinstance(wc, (int, float)) and wc > 0 else None
