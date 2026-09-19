"""四层写作锚点（圣经 / 创作材料 / 图谱 / 冷启动）。"""
from __future__ import annotations

import re

from app.core.logging import get_logger

from .textutils import _extract_md_section, _extract_volume_beats, _split_chapter_node

logger = get_logger("services.conversation_tools.anchors")


def _alias_match_keys(name: str, aliases: dict) -> set[str]:
    """角色名 + 别名展开（匹配用：苏承业 → {苏承业, 苏总, 苏董}）。"""
    keys = {name}
    for a in (aliases or {}).get(name, []) or []:
        if isinstance(a, str) and a.strip() and len(a.strip()) >= 2:
            keys.add(a.strip())
    return keys


# 写作锚点内部安全上限（字符）—— 只是防病态膨胀的兜底，**不是**预算分配点。
#
# 2026-09-16 修正：这里原本写死 [:1800]，而调用方 `_context.py` 用的是
# `dynamic_anchor_budget()`（3600 起、+4/章、4800 封顶）再按权重给本函数 65%
# —— 也就是 2340~3120 字符。内部 1800 把调用方的预算**白白卡掉了 540~1320 字符**，
# 且是硬截断（拦腰），而调用方那边本来有更讲究的 `_fit_budget_weighted`
# （配额化 + 整行装填，砍尾不砍头）。
#
# 所以正确的分工是：**本函数只管按重要性排序并返回完整内容，预算交给调用方**。
# 这里留 5000 只作安全网（> 调用方最大预算 4800），正常情况下不会触发。
_MAX_ANCHOR_CHARS = 5000


async def _build_writing_anchors(
    story_id: int,
    summary: str,
    prev_ending: str,
    protagonist_name: str = "",
    chapter_number: int | None = None,
) -> str:
    """聚合写作锚点（写前注入，防人设/设定越写越飘）。

    权重：创作蓝图为主菜（作者意图+状态），图谱事实为配菜（最小集：规范名/概念/角色现状）。
    零 LLM 成本：全部本地读取；失败静默降级，绝不阻塞写作。
    """
    blueprint_lines: list[str] = []
    # 上章实际在场名单（事实层 participants）：出场纪律第一优先级，蓝图/图谱共用
    participants: set[str] = set()
    if chapter_number:
        try:
            from app.services import memory_facts as _mf

            participants = await _mf.get_chapter_participants(story_id, chapter_number - 1)
        except Exception:
            participants = set()
    try:
        blueprint_lines = await _build_blueprint_anchor(
            story_id, chapter_number, protagonist_name, f"{summary}\n{prev_ending}", participants
        )
    except Exception as exc:
        logger.warning("蓝图锚点构建失败 story=%s: %s", story_id, exc)

    try:
        from app.services import memory_facts

        # 图谱配菜：近 100 章事实（窗口化，防 1200 章全量膨胀）
        # + chapter_end 时间切片：写第 N 章就只取第 N 章之前的事实。
        # 2026-09-16 补：此前不传 chapter_end，回改旧章时会把后面章节的伏笔与事件
        # 一起注进去 —— AI 于是知道「未来」、会写出尚未发生的情节。
        world = await memory_facts.get_story_world_state(
            story_id, last_n=100, chapter_end=chapter_number
        )
        characters = world.get("characters") or []
        if not any([
            characters,
            world.get("foreshadowing"),
            world.get("conflicts"),
            world.get("recent_events"),
            world.get("concepts"),
            world.get("locations"),
        ]):
            if not blueprint_lines:
                return ""
            return "\n".join(f"- {ln}" for ln in blueprint_lines)[:_MAX_ANCHOR_CHARS]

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
        # 在场名单：主角 + 上章 participants + 概要/上章结尾文本匹配（出场纪律三源合一）
        source = f"{summary}\n{prev_ending}"
        present_set: set[str] = set(participants)
        if protagonist_name:
            present_set.add(protagonist_name)
        for c in characters:
            nm = str(c.get("name", "")).strip()
            if len(nm) >= 2 and nm in source:
                present_set.add(nm)
        # 1. 角色规范名清单：只约束「在场角色」的命名一致性（全书名单会让 AI 提前用未来角色）
        present_names = [
            str(c.get("name", "")).strip()
            for c in characters
            if str(c.get("name", "")).strip() in present_set
        ][:10]
        # 全量规范名（含别名）：判断「关系对端是不是个真角色」用。
        # 起因（实测）：锚点里出现 `林渊与男人：陌生人`，而同一份锚点上一行还写着
        # 「禁止用『男人』等泛称替代已命名角色」—— 自相矛盾，且在教写手用泛称。
        known: set[str] = set()
        for c in characters:
            nm = str(c.get("name", "")).strip()
            if nm:
                known.add(nm)
                for a in (c.get("aliases") or []):
                    if isinstance(a, str) and a.strip():
                        known.add(a.strip())
        if present_names:
            lines.append(
                "角色规范名（本章在场角色，正文必须用规范名，"
                "禁止用「女孩/男人/老人」等泛称替代已命名角色；要引入新角色必须给出明确的新名字）："
                + "、".join(present_names)
            )
        # 2. 伏笔锚与冲突锚（**2026-09-20 上移**）：
        # 原排在锚点最后，而 `_fit_budget_weighted` 按「行顺序即重要性、砍尾不砍头」
        # 截断 —— 实测第 36 章被砍掉的正是这三块：4 条未收伏笔只送到 2 条，
        # 且第 2 条断在句中（「苏氏大厦地下三层的秘密」（第3），
        # 而那一章的题目就是「潜入地下三层」。排序即优先级，所以搬到这里。
        lines.extend(_foreshadow_lines(world))
        # 1.5 角色关键事件史（防张冠李戴）：谁做过什么（死因/关键行动）直接钉进上下文，
        # 模型就无法把「林建国坠楼」安到另一个角色的父亲头上。
        # 2026-09-16 由末尾**上移**至此：原先它排在最后，被 [:1800] 从尾部截断整段丢弃，
        # 而它恰恰是价值最高的一条约束（自称「写正文必须与之一致」）—— 排序即优先级。
        try:
            history = await memory_facts.get_character_event_history(
                story_id,
                names=sorted(present_set),
                per_person=3,
                chapter_end=chapter_number,
            )
            hist_lines = [
                f"人物·{h['name']}：" + "；".join(e[:50] for e in h["events"])
                for h in history[:8]
            ]
            if hist_lines:
                lines.append("角色关键事实（写正文必须与之一致，禁止张冠李戴）：")
                lines.extend(f"  - {ln}" for ln in hist_lines)
        except Exception:
            pass
        # 1.6 地点档案（2026-09-16 新增）：只注入「本章提到 / 最近出现」的地点，不给全量
        # 清单（红楼 637、西游 763 个 —— 全量既贵又稀释注意力）。目的：防写错地名、
        # 防写出不存在的地点、防把 A 地的景物安到 B 地。
        # 空间方位（谁在谁的哪边）**暂不注入**：它来自 LLM 推断且分置信度档，
        # 注入错误的方位比不注入更糟 —— 模型会自信地写错。
        locs = world.get("locations") or []
        if locs:
            mentioned = [
                loc for loc in locs
                if (loc.get("name") or "")
                and (
                    loc["name"] in source
                    or ((loc.get("parent") or "") and loc["parent"] in source)
                )
            ]
            picked = mentioned[:4] or locs[-3:]  # 本章未点名则退取最近出现的 3 个
            # 标签要说真话：退取来的「最近 3 个」不是「本章涉及」，写手会照着去那里
            loc_label = (
                "地点（本章涉及；写场景须与之一致，不要写出此地没有的景物）："
                if mentioned else
                "地点（本章概要未点名，以下为**最近出现过**的地点，仅供参考，"
                "不是本章舞台；写场景须与之一致，不要写出此地没有的景物）："
            )
            bits = []
            for loc in picked:
                nm = (loc.get("name") or "").strip()
                par = (loc.get("parent") or "").strip()
                desc = (loc.get("description") or "").strip()[:40]
                if not nm:
                    continue
                bits.append(nm + (f"（{par}）" if par else "") + (f"：{desc}" if desc else ""))
            if bits:
                lines.append(loc_label + "；".join(bits))
        # 作者固化设定（update_character_trait 写入）：注入对应角色，作者反馈不丢失
        trait_map: dict[str, str] = {}
        try:
            from app.core.analysis_engine import ensure_analysis_engine_importable

            ensure_analysis_engine_importable()
            from src.db.entity_override_store import load_overrides

            for o in await load_overrides(str(story_id)):
                if o.get("override_type") == "author_trait":
                    k = str(o.get("override_key") or "").strip()
                    t = str((o.get("override_json") or {}).get("trait") or "").strip()
                    if k and t:
                        trait_map[k] = t
        except Exception:
            pass
        # 2. 角色锚：主角 + 在场名单中的角色（最多 4 个），带现状与关系
        present = [nm for nm in present_names][:4]
        # 主角不在名单里时补到最前（每章都在场）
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
                # 引证从 40 字压到 24 字（2026-09-16）：约束「人物关系」靠的是
                # 「许三观与根龙：朋友」这一段，括号里的正文原句只是佐证。
                # 4 个角色 × 4 条 × 省 16 字 ≈ 256 字符，正好把「近期事件」从
                # 配额之外拉回来 —— 8 个段落全部在场，模型注意力才稳定
                # （`_fit_budget_weighted` 的设计意图：每层保底在场）。
                rel_texts = [
                    (r.get("fact") or "")[:24] for r in rels
                    if r.get("fact") and _rel_counterpart_known(_rel_counterpart(r.get("fact") or ""), known)
                ]
                if rel_texts:
                    bits.append("关系：" + "；".join(rel_texts))
            lines.append("角色·" + "，".join(bits))
        # 2/3. 伏笔锚与冲突锚已上移到「角色规范名」之后 —— 见下方 _foreshadow_lines
        # 4. 事件锚（时间线，防倒流）
        events = (world.get("recent_events") or [])[:5]
        if events:
            lines.append(
                "近期事件：" + "；".join((e.get("fact") or "")[:60] for e in events)
            )
        if not lines:
            if not blueprint_lines:
                return ""
            return "\n".join(f"- {ln}" for ln in blueprint_lines)[:_MAX_ANCHOR_CHARS]
        # 蓝图主菜放在最前：作者意图优先于图谱事实
        if blueprint_lines:
            lines = blueprint_lines + lines
        return "\n".join(f"- {ln}" for ln in lines)[:_MAX_ANCHOR_CHARS]
    except Exception as exc:
        logger.warning("写作锚点构建失败 story=%s: %s", story_id, exc)
        return ""


def _append_beat_lines(lines: list[str], chapters: list[dict], chapter_number: int) -> None:
    """章节节拍：相邻章名+概要（放锚点注入）。"""
    near = [
        c for c in chapters
        if c.get("number") and abs(c["number"] - chapter_number) <= 2
    ][:3]
    for c in near:
        text = str(c.get("name") or "")
        if c.get("summary"):
            text += f"：{str(c['summary'])[:60]}"
        lines.append(f"章节节拍：{text}")


async def _build_blueprint_anchor(
    story_id: int,
    chapter_number: int | None,
    protagonist_name: str = "",
    source_text: str = "",
    participants: set[str] | None = None,
) -> list[str]:
    """蓝图主菜：作者规划 + 写作状态（当前卷/本章节拍/伏笔埋收/禁止提前/纪律）。

    人物出场纪律：只注入「主角 + 本章概要/上一章结尾实际出现」的角色——
    蓝图人物状态是全书全集（含未来人物），全量注入会让 AI 提前写出未登场角色
    （孙姨/陈四海等），漫画生图也会被带偏。零 LLM 成本；蓝图不存在返回空列表。
    """
    from app.core.database import SessionLocal
    from app.services import blueprint_service

    with SessionLocal() as db:
        bp = blueprint_service.get_story_blueprint(db, story_id)
    if not bp:
        return []

    lines: list[str] = []
    progress = bp.get("progress") or {}

    # 蓝图版本标记：对话历史里旧蓝图信息可能残留，此标记告诉 AI 以当前版本为准
    bp_version = bp.get("version")
    if bp_version is not None:
        lines.append(f"蓝图版本：v{bp_version}（以当前版本为准，历史对话中的旧蓝图信息作废）")

    if progress.get("current_act"):
        lines.append(f"当前篇：{progress['current_act']}")
    if progress.get("current_volume"):
        lines.append(f"当前卷：{progress['current_volume']}")
    if progress.get("next_entry"):
        lines.append(f"下一章方向：{str(progress['next_entry'])[:120]}")
    for g in (progress.get("next_goals") or [])[:3]:
        lines.append(f"近期目标：{str(g)[:80]}")

    # 本章要讲什么故事 + 章节节拍（契约形态：long 篇→卷→章；short/script 单 act 平铺）
    if chapter_number:
        is_long = (bp.get("length_type") or "long") == "long"
        for act in bp.get("acts") or []:
            if is_long:
                for vol in act.get("volumes") or []:
                    rng = vol.get("range") or [0, 0]
                    if not (rng[0] <= chapter_number <= rng[1]):
                        continue
                    for c in (vol.get("chapters") or []):
                        if c.get("number") == chapter_number and c.get("story"):
                            lines.append(f"本章要讲的故事：{str(c['story'])[:200]}")
                            break
                    if vol.get("goal"):
                        lines.append(f"本卷目标：{str(vol['goal'])[:100]}")
                    _append_beat_lines(lines, vol.get("chapters") or [], chapter_number)
                    break
                break
            act_range = act.get("range") or [0, 0]
            if not (act_range[0] <= chapter_number <= act_range[1]):
                continue
            for c in (act.get("chapters") or []):
                if c.get("number") == chapter_number and c.get("story"):
                    lines.append(f"本章要讲的故事：{str(c['story'])[:200]}")
                    break
            _append_beat_lines(lines, act.get("chapters") or [], chapter_number)
            break

    # 本章伏笔埋收 + 回收预警窗口（payoff 临近 5 章内提前铺垫，防"到点才想起来"）
    for f in bp.get("foreshadowing") or []:
        seed = str(f.get("seed") or "")
        setup = f.get("setup_chapter")
        payoff = f.get("payoff_chapter")
        resolved = str(f.get("status") or "") == "resolved"
        if chapter_number and setup == chapter_number:
            lines.append(f"本章要埋的伏笔：{seed[:60]}")
        if chapter_number and payoff == chapter_number and not resolved:
            lines.append(f"本章要回收的伏笔：{seed[:60]} → {str(f.get('payoff') or '')[:60]}")
        elif chapter_number and payoff and not resolved:
            gap = int(payoff) - chapter_number
            if 0 < gap <= 5:
                lines.append(f"即将回收的伏笔（还有 {gap} 章，注意铺垫）：{seed[:60]}")

    # 人物状态：只注入「主角 + 上章实际在场」的角色（出场纪律，防提前登场/漏带）
    # 在场判定优先级：事实层 participants > 概要/上章结尾文本匹配（含别名归一）
    aliases = bp.get("aliases") or {}
    present_names = {protagonist_name} if protagonist_name else set()
    present_names |= participants or set()
    for c in bp.get("characters_state") or []:
        nm = str(c.get("name") or "")
        if any(k in source_text for k in _alias_match_keys(nm, aliases)):
            present_names.add(nm)
    for c in (bp.get("characters_state") or [])[:8]:
        nm = str(c.get("name") or "")
        if nm not in present_names:
            continue
        state = str(c.get("state") or "").strip()
        # 空状态不占预算：实测 5 行全是「人物状态：许三观——」（破折号后为空），
        # 白吃 58 字符，且把「角色关键事实」挤出了预算。
        if not state:
            continue
        lines.append(f"人物状态：{nm}——{state[:60]}")

    # 禁止提前（最高优先级约束）
    for f in (progress.get("forbidden") or [])[:4]:
        lines.append(f"禁止提前：{str(f)[:100]}")

    # 创作纪律（前3条）
    for d in (bp.get("discipline") or [])[:3]:
        lines.append(f"创作纪律：{str(d)[:100]}")

    return lines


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


def _rel_counterpart(fact: str) -> str:
    """从关系事实里取对端名字：`林渊与男人：陌生人（…）` → `男人`。"""
    m = re.match(r"^[^与]+与([^：:（(]+)", fact or "")
    return m.group(1).strip() if m else ""


def _generic_person_words() -> frozenset[str]:
    """复用引擎那份泛称表（不在锚点里再抄一遍清单）。"""
    try:
        from src.extraction.fact_validator._data import _GENERIC_PERSON_WORDS

        return _GENERIC_PERSON_WORDS
    except Exception:  # noqa: BLE001 引擎不可用时退化为只做「是不是真角色」检查
        return frozenset()


def _rel_counterpart_known(counterpart: str, known: set[str]) -> bool:
    """对端必须是真角色**且不是泛称**，否则这条关系不注入。

    实测筛掉的是 `林渊与男人` / `林渊与女人` —— 泛称被当成角色名注入，
    既与锚点自己的「禁止用泛称」自相矛盾，又会反向教写手用泛称。
    注意：光靠 `known` 挡不住，因为图谱写手**真的把「男人」存成了角色实体**；
    必须再查一次泛称表。
    """
    return bool(counterpart) and counterpart in known and counterpart not in _generic_person_words()


def _foreshadow_lines(world: dict) -> list[str]:
    """未收伏笔 + 活跃冲突两块锚点内容（抽成函数是为了能测）。"""
    out: list[str] = []
    # 2026-09-20 实测修正：状态在**顶层字段** `status`，`attributes.status` 全库 384 条
    # 全是 None。原写法 `.get("status", "pending")` 于是恒等于默认值 "pending" ——
    # 过滤条件形同不存在，**已回收（paid_off）的伏笔也会被当成「未收伏笔」注入**，
    # 教写手去推进一条已经收掉的线。
    pending = [
        f for f in (world.get("foreshadowing") or [])
        if str(f.get("status") or (f.get("attributes") or {}).get("status") or "pending")
        in ("pending", "待回收", "")
    ][:4]
    if pending:
        out.append(
            "未收伏笔：" + "；".join(
                f"「{f.get('name')}」（{(f.get('summary') or '')[:40]}）" for f in pending
            )
        )
    conflicts = (world.get("conflicts") or [])[:3]
    if conflicts:
        out.append("活跃冲突：" + "；".join((c.get("fact") or "")[:60] for c in conflicts))
    return out
