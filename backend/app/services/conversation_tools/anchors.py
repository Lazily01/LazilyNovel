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


def _condition_lines(
    conds: list[dict],
    protagonist_name: str,
    participants: set[str],
    source_text: str,
    aliases: dict,
    cap: int = 6,
) -> list[str]:
    """人物连续性起点（每行带章号来源）；空输入/无在场角色返回 []。

    在场过滤与排序同规范名清单的纪律：主角 → 上章参与者 → 概要/上章结尾
    点名（含别名）；泛称（男人/老人）不进 —— 泛称全路径过滤。
    """
    present = [
        c for c in conds
        if _usable_person_name(c["name"])
        and (
            c["name"] == protagonist_name
            or c["name"] in participants
            or any(k in source_text for k in _alias_match_keys(c["name"], aliases))
        )
    ]
    present.sort(
        key=lambda c: (c["name"] != protagonist_name, c["name"] not in participants)
    )
    lines = [
        f"{c['name']}（截至第{c['chapter']}章）：{c['condition'][:70]}"
        for c in present[:cap]
    ]
    if not lines:
        return []
    return [
        "人物最近状态（截至所列章的写作起点）：",
        "  肖像供辨认；衣着、动作和临时情绪可随场景、合理时间过渡或相应事件自然变化，无需全章逐项维持或复述。",
        "  死亡、羁押、重伤等持续处境不能无依据消失；转变须有合理原因、经过及时间支撑，作者明确的永久规则仍优先。",
    ] + [
        f"  - {ln}" for ln in lines
    ]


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
    *, include_plan: bool = True,
) -> tuple[str, str]:
    """返回 **(核心约束段, 主体段)** 两段，交给调用方按各自权重分配预算。

    核心段 = 未收伏笔 + 活跃冲突（唯一来源，丢了就无法补救）；
    主体段 = 蓝图 / 世界观 / 规范名 / 角色事实 / 地点 / 关系 / 近期事件。
    合成一段是历史写法，但那样核心段只能「排在前面」而不能「保底在场」。
    """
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

            participants = await _mf.get_chapter_participants(story_id, chapter_number - 1, verified_only=True)
        except Exception:
            participants = set()
    try:
        if include_plan:
            blueprint_lines = await _build_blueprint_anchor(
                story_id, chapter_number, protagonist_name, f"{summary}\n{prev_ending}", participants
            )
    except Exception as exc:
        logger.warning("蓝图锚点构建失败 story=%s: %s", story_id, exc)

    try:
        from app.services import memory_facts

        # 图谱配菜：近 100 章事实（窗口化，防 1200 章全量膨胀）
        # + chapter_end 时间切片：写第 N 章只取第 N-1 章及以前的事实。
        # 2026-09-16 补：此前不传 chapter_end，回改旧章时会把后面章节的伏笔与事件
        # 一起注进去；传 N 仍会把本章旧稿的抽取结果反喂给重写任务。
        world = await memory_facts.get_story_world_state(
            story_id, last_n=100,
            chapter_end=chapter_number - 1 if chapter_number else None,
            verified_only=True,
            **({} if include_plan else {"include_planned_foreshadowing": False}),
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
                return "", ""
            return "", "\n".join(f"- {ln}" for ln in blueprint_lines)[:_MAX_ANCHOR_CHARS]

        lines: list[str] = []
        # 0. 图谱概念是抽取线索；蓝图/圣经固定规则原文已在 blueprint_lines 中优先注入。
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
            and _usable_person_name(str(c.get("name", "")))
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
        if not present_names:
            # 事实层还没有角色时的兜底（2026-09-22）：新书首章、或空章被跳过抽取时，
            # 事实为空 → 写手连人物名字都拿不到，只能自己编（实测书 108：规划里是
            # 陈默，正文写成「林墨」）。这里只借**蓝图人物名单里的名字**，
            # 不借状态 —— 状态仍以逐章事实为准，避免早前「终局快照泄未来」的老病。
            try:
                from app.core.database import SessionLocal as _SL
                from app.services import blueprint_service as _bps

                with _SL() as _db:
                    _bp = _bps.get_story_blueprint(_db, story_id) or {}
                bp_names = [
                    str(c.get("name") or "").strip()
                    for c in (_bp.get("characters_state") or [])
                ]
                bp_names = [n for n in bp_names if n and _usable_person_name(n)
                            and (n == protagonist_name or n in present_set or n in source)]
                if protagonist_name and protagonist_name not in bp_names:
                    bp_names.insert(0, protagonist_name)
                present_names = bp_names[:10]
            except Exception as exc:  # noqa: BLE001 兜底失败不影响其余锚点
                logger.debug("蓝图人物名单兜底失败 story=%s: %s", story_id, exc)

        if present_names:
            pronoun_map = _resolve_character_pronouns(story_id, chapter_number, present_names, {})
            locked_bits = [
                f"{nm}={pronoun_map[nm]}"
                for nm in present_names
                if nm in pronoun_map
            ]
            lock_suffix = (
                f"；代词锁定（全书沿用，严禁前他后她）：{'、'.join(locked_bits)}"
                if locked_bits else ""
            )
            lines.append(
                "角色规范名（本章涉及的已命名角色，不代表必须出场；正文沿用规范名，"
                f"未实名角色沿用原文明确定的称呼，不凭空起名，不因同职业合并身份{lock_suffix}）："
                + "、".join(present_names)
            )
        # 2. 伏笔锚与冲突锚 —— **不放进 lines，单独成段返回**（2026-09-20 修）。
        # 演进：原先排在锚点最后 → 被预算砍尾砍掉（实测只剩 2/4 条且断在句中）→
        # 上移（只是提高优先级，满载时仍被砍，我自己写的测试测出来的）→
        # 现在改成**独立配额的一段**：`_fit_budget_weighted` 的「每层保底在场」
        # 机制本来就是给这种情况用的（蓝图/圣经/材料各占权重），
        # 塞在图谱段内部就享受不到保底。调用方按 (core 0.15 / main 0.50) 两段提交。
        core_lines: list[str] = _foreshadow_lines(world)
        # 前文观察的来源不能只保留概述：录像/转述与亲眼现场有不同的信息权限。
        # 仅从已验证的近期事件取与当前请求匹配的原句，不读取未来章或猜身份。
        source_terms = set(re.findall(r"(?=([\u4e00-\u9fff]{2}))", source))
        source_terms.update(re.findall(r"[A-Za-z0-9]{2,}", source))
        prior_events = sorted(world.get("recent_events") or [], key=lambda event:
            -sum(term in ((event.get("fact") or "") + (event.get("evidence") or ""))
                 for term in source_terms))
        evidence_lines = []
        for event in prior_events:
            evidence = (event.get("evidence") or "").strip()
            if not evidence or len(evidence) > 400:
                continue
            if not any(term in ((event.get("fact") or "") + evidence) for term in source_terms):
                continue
            evidence_lines.append(f"{event.get('fact') or ''}；原句：{evidence}")
            if len(evidence_lines) == 2:
                break
        if evidence_lines:
            core_lines.extend(["前文相关事件来源（原句优先，观察/转述不改为亲眼现场）：", *evidence_lines])
        # 1.5 角色关键事件史（防张冠李戴）：谁做过什么（死因/关键行动）直接钉进上下文，
        # 模型就无法把「林建国坠楼」安到另一个角色的父亲头上。
        # 2026-09-16 由末尾**上移**至此：原先它排在最后，被 [:1800] 从尾部截断整段丢弃，
        # 而它恰恰是价值最高的一条约束（自称「写正文必须与之一致」）—— 排序即优先级。
        try:
            history = await memory_facts.get_character_event_history(
                story_id,
                names=sorted(present_set),
                per_person=3,
                chapter_end=chapter_number - 1 if chapter_number else None,
                verified_only=True,
            )
            hist_lines = [
                f"人物·{h['name']}：" + "；".join(e[:50] for e in h["events"])
                for h in history[:8]
                if _usable_person_name(h.get("name", ""))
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
        present = [nm for nm in present_names if _usable_person_name(nm)][:4]
        # 主角不在名单里时补到最前（每章都在场）
        if protagonist_name and protagonist_name not in present:
            present = [protagonist_name, *present][:4]
        for name in present:
            profile = await memory_facts.get_character_profile(
                story_id, name,
                chapter_end=chapter_number - 1 if chapter_number else None,
                verified_only=True,
            )
            if not profile:
                continue
            bits = [name]
            props = profile.get("properties", {}) or {}
            state = (props.get("current_state") or "").strip()
            if state:
                bits.append(f"现状：{state[:60]}")
            if name in trait_map:
                bits.append(f"作者设定：{trait_map[name][:80]}")
            for setting in (profile.get("author_settings") or [])[:4]:
                bits.append(f"作者固定设定：{setting[:160]}")
            rels = (profile.get("relationships") or [])[:4]
            if rels:
                # 引证从 40 字压到 24 字（2026-09-16）：约束「人物关系」靠的是
                # 「许三观与根龙：朋友」这一段，括号里的正文原句只是佐证。
                # 4 个角色 × 4 条 × 省 16 字 ≈ 256 字符，正好把「近期事件」从
                # 配额之外拉回来 —— 8 个段落全部在场，模型注意力才稳定
                # （`_fit_budget_weighted` 的设计意图：每层保底在场）。
                rel_texts = [
                    (r.get("fact") or "")[:24] for r in rels
                    if r.get("fact") and _rel_usable(r.get("fact") or "", known)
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
                return "", ""
            return "", "\n".join(f"- {ln}" for ln in blueprint_lines)[:_MAX_ANCHOR_CHARS]
        # 蓝图主菜放在最前：作者意图优先于图谱事实
        if blueprint_lines:
            lines = blueprint_lines + lines
        return "\n".join(f"- {ln}" for ln in core_lines), "\n".join(
            f"- {ln}" for ln in lines
        )[:_MAX_ANCHOR_CHARS]
    except Exception as exc:
        logger.warning("写作锚点构建失败 story=%s: %s", story_id, exc)
        return "", "\n".join(f"- {ln}" for ln in blueprint_lines)[:_MAX_ANCHOR_CHARS]


def _range_bounds(rng) -> tuple[int, int]:
    """卷/幕的章节范围 → (lo, hi)，容忍 null。

    2026-09-20 实测：故事 92 的蓝图 range 是 `[n, None]`，原写法
    `rng[0] <= chapter_number <= rng[1]` 直接抛
    TypeError: '<=' not supported between instances of 'int' and 'NoneType'
    —— 于是**那本书的锚点静默退化成空**（蓝图锚点 + 写作锚点双双失败），
    而作者只会看到「锚点好像没生效」。缺上界按「开放区间」处理（用大数），
    因为「当前卷还没写完」是常见状态，不该因此整本书丢锚点。
    """
    seq = list(rng) if rng else []
    lo_raw = seq[0] if len(seq) > 0 else None
    hi_raw = seq[1] if len(seq) > 1 else None
    lo = lo_raw if isinstance(lo_raw, int) else 0
    hi = hi_raw if isinstance(hi_raw, int) else 10**9
    return lo, hi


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


def _fixed_rule_lines(
    blueprint: dict, bible: dict, *, chapter_number: int | None = None,
) -> list[str]:
    """把作者固定规则原文放在锚点最前；超预算时明示还有规则未注入。"""
    from app.services.planning_guard import extract_author_hard_rules, filter_rule_by_chapter

    author_rules = extract_author_hard_rules(str(bible.get("author_prompt") or ""))
    bp_rules = blueprint.get("rules")
    valid_bp_rules = (
        [r.strip() for r in bp_rules if isinstance(r, str) and r.strip()]
        if isinstance(bp_rules, list) else []
    )
    source = "蓝图" if valid_bp_rules else "故事圣经"
    raw = valid_bp_rules if valid_bp_rules else bible.get("world_rules") or []
    if not isinstance(raw, list):
        raw = []
    candidates = [(rule, "作者原始输入") for rule in author_rules]
    candidates.extend((rule, source) for rule in raw)

    lines: list[str] = []
    seen: set[str] = set()
    used = 0
    omitted = 0
    # 规则占主锚点的一小段，不挤掉人物、伏笔和近期事件；余量留给省略提示。
    rule_budget = 560
    for value, source in candidates:
        rule = filter_rule_by_chapter(
            value.strip() if isinstance(value, str) else "", chapter_number,
        )
        if not rule or rule in seen:
            continue
        seen.add(rule)
        line = f"固定世界规则（{source}原文）：{rule}"
        if used + len(line) + 1 <= rule_budget:
            lines.append(line)
            used += len(line) + 1
        else:
            omitted += 1
    if omitted:
        lines.append(f"固定世界规则：另有 {omitted} 条未全部注入，请核对蓝图或故事圣经。")
    return lines


_ROLE_FEMALE_HINTS = ("妹妹", "姐姐", "母亲", "妈妈", "女儿", "女孩", "少女", "妻子", "女主", "夫人", "小姐", "姑姑", "阿姨")
_ROLE_MALE_HINTS = ("哥哥", "弟弟", "父亲", "爸爸", "儿子", "男人", "少年", "丈夫", "男主", "叔叔", "伯父")


def _normalize_pronoun(gender_val: object, role_val: object = "") -> str | None:
    raw = str(gender_val or "").strip().lower()
    if raw in ("女", "女性", "female", "f", "她"):
        return "她"
    if raw in ("男", "男性", "male", "m", "他"):
        return "他"
    role = str(role_val or "").strip()
    if role:
        if any(h in role for h in _ROLE_FEMALE_HINTS) and not any(h in role for h in _ROLE_MALE_HINTS):
            return "她"
        if any(h in role for h in _ROLE_MALE_HINTS) and not any(h in role for h in _ROLE_FEMALE_HINTS):
            return "他"
    return None


def _scan_text_pronoun(text: str, name: str) -> tuple[int, int]:
    """统计字符近邻窗口内该角色的「他/她」出现次数，用于首章定型后跨章锁定性别。"""
    if not text or not name:
        return 0, 0
    he = 0
    she = 0
    # 跳过「」/“”内的对话自称他称，优先统计叙述层紧随角色名之后出现的第三方代词
    from app.services.chapter_text import html_to_text

    plain = html_to_text(text) if "<" in text else text
    escaped = re.escape(name)
    for m in re.finditer(rf"{escaped}[^。！？!?；;\n]{{0,24}}?([他她])", plain):
        # 句段间如出现别的常见人物指代隔断过多只取首代词，但若夹杂“他她”并列（如一男一女）仍温和累积
        if m.group(1) == "他":
            he += 1
        else:
            she += 1
    return he, she


def _resolve_character_pronouns(
    story_id: int | None,
    chapter_number: int | None,
    names: list[str],
    bible: dict,
) -> dict[str, str]:
    """锁定每个角色的第三人称代词（他/她）：圣经显式性别 > 角色定位关键词 > 最早出场章确立的代词。"""
    result: dict[str, str] = {}
    people = [bible.get("protagonist") or {}, *(bible.get("supporting_cast") or [])]
    for person in people:
        if not isinstance(person, dict):
            continue
        nm = str(person.get("name") or "").strip()
        if not nm:
            continue
        pron = _normalize_pronoun(person.get("gender") or person.get("sex"), person.get("role"))
        if pron:
            result[nm] = pron

    unresolved = [nm for nm in dict.fromkeys(names) if nm and nm not in result]
    if unresolved and story_id and chapter_number and chapter_number > 1:
        try:
            from app.core.database import SessionLocal
            from shared.models.chapter import Chapter

            with SessionLocal() as db:
                rows = (
                    db.query(Chapter.chapter_number, Chapter.novel_content)
                    .filter(
                        Chapter.story_id == story_id,
                        Chapter.chapter_number < chapter_number,
                        Chapter.novel_content.isnot(None),
                    )
                    .order_by(Chapter.chapter_number.asc())
                    .limit(10)
                    .all()
                )
            counts: dict[str, list[int]] = {nm: [0, 0] for nm in unresolved}
            for _num, content in rows:
                if not content:
                    continue
                for nm in unresolved:
                    if counts[nm][0] + counts[nm][1] >= 4:
                        # 已经在最早出现的那几章确立代词，不再被后期误写带偏
                        continue
                    he, she = _scan_text_pronoun(content, nm)
                    counts[nm][0] += he
                    counts[nm][1] += she
            for nm, (he, she) in counts.items():
                if he >= 2 and he >= she * 2:
                    result[nm] = "他"
                elif she >= 2 and she >= he * 2:
                    result[nm] = "她"
        except Exception:
            pass
    return result


def _mannerism_hit_paragraphs(text: str, mannerism: str) -> int:
    """统计标志动作在近章正文里被「换着说法重复」的段落数。

    只做字面 2-gram 共现：人物卡写「摘下眼镜擦镜片」，正文写成
    「把眼镜摘下来擦了擦」也能命中，避免要求模型逐字复述。
    """
    toks = {mannerism[i:i + 2] for i in range(max(len(mannerism) - 1, 0))}
    toks = {tok for tok in toks if len(tok) == 2}
    if len(toks) < 2:
        return 0
    hits = 0
    for para in re.split(r"\n+", text or ""):
        if sum(1 for tok in toks if tok in para) >= 2:
            hits += 1
    return hits


def _planned_identity_lines(
    bible: dict,
    protagonist_name: str,
    source_text: str,
    participants: set[str],
    *,
    pronoun_map: dict[str, str] | None = None,
    recent_text: str = "",
) -> list[str]:
    """初始人物卡不依赖正文抽取；只注入本章涉及人物，不泄露未来人物状态。"""
    people = [bible.get("protagonist") or {}, *(bible.get("supporting_cast") or [])]
    lines = []
    used = 0
    pmap = pronoun_map or {}
    for person in people:
        if not isinstance(person, dict):
            continue
        name = str(person.get("name") or "").strip()
        if not name or not (name == protagonist_name or name in source_text or name in participants):
            continue
        fields = []
        locked_pronoun = pmap.get(name) or _normalize_pronoun(
            person.get("gender") or person.get("sex"), person.get("role"),
        )
        for key, label in (
            ("gender", "性别"),
            ("age", "年龄"),
            ("role", "规划身份"),
            ("personality", "性格"),
            ("speech", "说话腔调"),
            ("mannerism", "标志动作"),
            ("contempt", "轻蔑口头习惯"),
            ("drive", "人物卡原话"),
        ):
            value = person.get(key)
            if value not in (None, ""):
                fields.append(f"{label}：{str(value).strip()[:60]}")
        mannerism = str(person.get("mannerism") or "").strip()
        if mannerism and recent_text:
            hits = _mannerism_hit_paragraphs(recent_text, mannerism)
            if hits >= 2:
                fields.append(
                    f"重复动作警戒：「{mannerism}」在最近章节已出现 {hits} 次，"
                    "本章至多 1 次，且不得再用它作人物出场或思考的固定动作"
                )
        if locked_pronoun:
            fields.append(f"全书代词锁定：必须统一用「{locked_pronoun}」，严禁改写为「{'她' if locked_pronoun == '他' else '他'}」")
        if not fields:
            continue
        line = f"初始人物卡·{name}：" + "；".join(fields)
        if used + len(line) > 960:
            continue
        used += len(line)
        lines.append(line)
    if lines:
        lines.insert(0, "本章人物的初始身份依据（最新作者明确修改优先；未提供的精确年龄等不要凭空添加；规划中的后来发展不代表已经发生）：")
    return lines


def _linked_draft_author_prompt(db, story_id: int) -> str:
    """旧作品兜底：只认已与同一作品关联的一句话向导快照。"""
    import json

    from app.models.story_draft import StoryDraft

    draft = (
        db.query(StoryDraft)
        .filter(
            StoryDraft.story_id == story_id,
            StoryDraft.kind == "gen_wizard",
            StoryDraft.status == "created",
        )
        .order_by(StoryDraft.id.desc())
        .first()
    )
    if draft is None:
        return ""
    saved = json.loads(draft.payload)
    return saved.get("prompt", "") if isinstance(saved, dict) and isinstance(saved.get("prompt"), str) else ""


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
    （孙姨/陈四海等），漫画生图也会被带偏。零 LLM 成本；缺少规划时仍保留上章事实线索。
    """
    from app.core.database import SessionLocal
    from app.services import blueprint_service

    recent_text = ""
    with SessionLocal() as db:
        bp = blueprint_service.get_story_blueprint(db, story_id) or {}
        from app.services.story_service import get_story_bible

        try:
            bible = get_story_bible(db, story_id) or {}
            if not isinstance(bible, dict):
                bible = {}
        except Exception as exc:
            logger.warning("故事圣经固定规则读取失败 story=%s: %s", story_id, exc)
            bible = {}
        if not bible.get("author_prompt"):
            try:
                legacy_prompt = _linked_draft_author_prompt(db, story_id)
                if legacy_prompt:
                    bible["author_prompt"] = legacy_prompt
            except Exception as exc:
                logger.debug("旧向导原始输入读取失败 story=%s: %s", story_id, exc)
        if chapter_number and chapter_number > 1:
            try:
                from app.services.chapter_text import html_to_text
                from shared.models.chapter import Chapter

                rows = (
                    db.query(Chapter.novel_content)
                    .filter(
                        Chapter.story_id == story_id,
                        Chapter.chapter_number < chapter_number,
                        Chapter.novel_content.isnot(None),
                    )
                    .order_by(Chapter.chapter_number.desc())
                    .limit(3)
                    .all()
                )
                recent_text = "\n".join(html_to_text(r[0]) for r in rows if r[0])
            except Exception as exc:
                logger.debug("近章正文读取失败 story=%s: %s", story_id, exc)
    # 导入书可没有规划；章内状态、情绪和未实名参与者不依赖蓝图存在。
    if not bp and not bible and not chapter_number:
        return []

    lines = _fixed_rule_lines(bp, bible, chapter_number=chapter_number)
    cast_names = [
        str(p.get("name") or "").strip()
        for p in [bible.get("protagonist") or {}, *(bible.get("supporting_cast") or [])]
        if isinstance(p, dict) and p.get("name")
    ]
    pronoun_map = _resolve_character_pronouns(story_id, chapter_number, cast_names, bible)
    lines.extend(_planned_identity_lines(
        bible, protagonist_name, source_text, participants or set(),
        pronoun_map=pronoun_map, recent_text=recent_text,
    ))
    progress = bp.get("progress") or {}
    full_story = str(bp.get("full_story") or bible.get("full_story") or "").strip()
    if full_story:
        # 这是作者确认过的整书走向，不是模型每章重新编的剧情。截断只影响
        # 注入长度，不改变蓝图/故事圣经中的原文。
        lines.append(f"全书完整故事（作者确认，后续章节不得改写结局方向）：{full_story[:1200]}")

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
                matched_volume = False
                for vol in act.get("volumes") or []:
                    lo, hi = _range_bounds(vol.get("range"))
                    if not (lo <= chapter_number <= hi):
                        continue
                    matched_volume = True
                    for c in (vol.get("chapters") or []):
                        if c.get("number") == chapter_number and c.get("story"):
                            lines.append(f"本章要讲的故事：{str(c['story'])[:200]}")
                            break
                    if vol.get("goal"):
                        lines.append(f"本卷目标：{str(vol['goal'])[:100]}")
                    _append_beat_lines(lines, vol.get("chapters") or [], chapter_number)
                    break
                if matched_volume:
                    break
                continue
            act_lo, act_hi = _range_bounds(act.get("range"))
            if not (act_lo <= chapter_number <= act_hi):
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

    # 禁止提前（最高优先级约束）
    for f in (progress.get("forbidden") or [])[:4]:
        lines.append(f"禁止提前：{str(f)[:100]}")

    # 人物连续性起点（带来源章，允许有依据的状态变化；2026-09-21 重构数据源）：
    # 旧注入读蓝图 characters_state —— 无章号的建书/分析终局快照，实测第 9 章
    # 的锚点里就写着「周天豪——判刑」（第 25 章才发生）：早期章节泄未来、
    # 后期章节恒过期。新源 = chapter_facts 逐章 appearance 按章派生，带章号，
    # 写手才知道这是什么时候的状态、是否已被上一章交代。
    if chapter_number:
        try:
            from app.services import memory_facts as _mf

            conds = await _mf.get_character_conditions(story_id, None, chapter_number - 1, verified_only=True)
        except Exception as exc:
            logger.warning("人物状态读取失败 story=%s: %s", story_id, exc)
            conds = []
        lines.extend(_condition_lines(
            conds, protagonist_name, participants or set(), source_text,
            bp.get("aliases") or {},
        ))
        try:
            affect = await _mf.get_chapter_affect_hints(story_id, chapter_number - 1, verified_only=True)
        except Exception as exc:
            logger.warning("本章情绪线索读取失败 story=%s: %s", story_id, exc)
            affect = []
        if affect:
            lines.append("最近章情绪／态度是有出处的起点线索，本章可随事件自然变化，不是永久性格或善恶规则：")
            for entry in affect[:6]:
                emotions = entry["emotions"][-1:]
                attitudes = entry["attitudes"][-2:]
                for observation in (*emotions, *attitudes):
                    target = f"对{observation['target']}" if observation.get("target") else "情绪"
                    if observation.get("basis") == "author":
                        lines.append(f"作者纠正（仅第{entry['chapter']}章） {entry['name']} {target}：{observation['label']}"
                            + (f"；作者说明：{observation['author_note'][:100]}" if observation.get("author_note") else ""))
                    else:
                        basis = "行为推断" if observation.get("basis") == "behavior" else "原文词句"
                        lines.append(f"第{entry['chapter']}章 {entry['name']} {target}：{observation['label']}（{basis}）；原句：{observation['evidence'][:100]}")
                for note in entry.get("author_observation_notes") or []:
                    lines.append(f"第{entry['chapter']}章 {entry['name']}：{note}；不将被清除的标签当成确定状态。")
        try:
            local = await _mf.get_local_participant_hints(story_id, chapter_number - 1, verified_only=True)
        except Exception as exc:
            logger.warning("未实名参与者读取失败 story=%s: %s", story_id, exc)
            local = []
        if local:
            lines.append("上章未实名参与者（保留具体行为，不因同职业/称呼就认定跨章同一人，不编造姓名）：")
            for entry in local[:6]:
                lines.append(f"第{entry['chapter']}章 {entry['name']}；原句：{entry['evidence'][:100]}")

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
    """作品规划材料锚点（角色 DNA / 情绪节拍表 / 确认表），写前注入。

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
    核心冲突 → 图谱概念；固定世界规则原文由 _build_blueprint_anchor 优先注入；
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
    """每章目标字数：圣经 → 蓝图 spec → 规划文本「N字/章」→ 平台默认。

    2026-09-22 实测：向导建的书 spec.target_words=0、圣经无 word_count，
    而 spec 文本里明写着「2500字/章」——目标没注入，模型于是把 2500 写成
    4100~5400 字，生成时间直接翻倍。这里补上兜底，保证目标总能拿到。
    """
    bible = await _load_bible(story_id)
    wc = (bible or {}).get("word_count")
    if isinstance(wc, (int, float)) and wc > 0:
        return int(wc)

    bp = await _load_blueprint_spec(story_id)
    if bp:
        tw = bp.get("target_words")
        if isinstance(tw, (int, float)) and tw > 0:
            return int(tw)
        blob = " ".join(str(v) for v in bp.values() if isinstance(v, str))
        m = re.search(r"(\d{3,4})\s*字\s*/?\s*章", blob)
        if m:
            return int(m.group(1))
    # 完全没有任何规划信息（老书/测试书）→ 不硬套默认值，保持原行为（无目标）
    return None


async def _load_blueprint_spec(story_id: int) -> dict | None:
    """蓝图 spec（题材/总章数/每章字数）；失败返回 None。"""
    try:
        import json as _json

        from app.core.database import SessionLocal
        from app.models.analysis_result import AnalysisResult

        with SessionLocal() as db:
            row = (
                db.query(AnalysisResult)
                .filter(
                    AnalysisResult.story_id == story_id,
                    AnalysisResult.analysis_type == "story_blueprint",
                )
                .order_by(AnalysisResult.id.desc())
                .first()
            )
            if not row or not row.payload:
                return None
            payload = _json.loads(row.payload)
            spec = payload.get("spec")
            return spec if isinstance(spec, dict) else None
    except Exception:  # noqa: BLE001 取不到就走下一级兜底
        return None


def _rel_counterpart(fact: str) -> str:
    """从关系事实里取对端名字：`林渊与男人：陌生人（…）` → `男人`。"""
    m = re.match(r"^[^与]+与([^：:（(]+)", fact or "")
    return m.group(1).strip() if m else ""


def _pure_title_words() -> frozenset[str]:
    """引擎那份「纯称谓」表（太尉/师父/秘书 …），复用不重抄。"""
    try:
        from src.extraction.fact_validator._data import _PURE_TITLE_WORDS

        return _PURE_TITLE_WORDS
    except Exception:  # noqa: BLE001
        return frozenset()


def _generic_person_words() -> frozenset[str]:
    """复用引擎那份泛称表（不在锚点里再抄一遍清单）。"""
    try:
        from src.extraction.fact_validator._data import _GENERIC_PERSON_WORDS

        return _GENERIC_PERSON_WORDS
    except Exception:  # noqa: BLE001 引擎不可用时退化为只做「是不是真角色」检查
        return frozenset()


def _usable_person_name(name: str) -> bool:
    """这个名字能不能当角色名用（**泛称一律不可用**）。

    2026-09-20 对抗审查发现：过滤只设在「关系」一处，且只看「与」之后那一个名字，
    于是 `男人与林渊：陌生人` 直接放行（memory_facts 渲染时用 resolved 做主语）。
    全库扫描实测泛称仍在 63~86 处占据「声明的名字位」，包括「角色规范名」那一行本身。
    所以判定抽成一个函数，所有注入点都过一遍。
    """
    nm = (name or "").strip()
    if not nm or nm in _generic_person_words():
        return False
    # 纯职称也不是名字（实测：规范名行里 `何秘书` 与 `秘书` 并列，后者是职称）
    return nm not in _pure_title_words()


def _rel_usable(fact: str, known: set[str]) -> bool:
    """关系事实能不能注入：**主语与对端都不能是泛称**。

    实测泄漏样例（书 69/84）：`男人与林渊：陌生人`、`女人与林渊：陌生人`、`老人与陈屿：熟人`
    —— 全是泛称做主语。原 `_rel_counterpart_known` 只查对端，抓不到。
    """
    m = re.match(r"^([^与]+)与([^：:（(]+)", fact or "")
    if not m:
        return False
    subject, counterpart = m.group(1).strip(), m.group(2).strip()
    if not _usable_person_name(subject):
        return False
    if not _usable_person_name(counterpart):
        return False
    # 对端还得是本书真角色（防「林渊与路人甲」这类编出来的对端）
    return counterpart in known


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


async def _build_writing_anchors_text(*args, **kwargs) -> str:
    """旧签名（单串）的薄包装：给那些只需要一整块文本的调用方用。"""
    core, main = await _build_writing_anchors(*args, **kwargs)
    return f"{core}\n{main}".strip() if core else main
