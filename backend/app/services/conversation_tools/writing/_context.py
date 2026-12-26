"""写章/规划上下文装载 + 写后状态速查。"""
from __future__ import annotations
import re

from sqlalchemy import or_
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


def _fmt_pack_value(value: object) -> str:
    """包参数值 → prompt 里好读的短文本（列表别写成 python repr）。"""
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and all(isinstance(v, (int, float)) for v in value):
            return f"{value[0]}-{value[1]}"
        return "、".join(str(v) for v in value)
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def _pack_constraint_block(constraint: dict) -> str:
    """把 style_constraint 里的写作包（文风规则/可核对参数/目标平台）拼成 prompt 段。

    为什么从这里取而不是运行时查包：写作链路每章都跑，包文件可能因版本变更新增
    字段；建书时已把当时选中的 rules/params 快照进 style_constraint，写章按快照
    执行才与「用户选的那一刻」一致（后改包不会悄悄改掉在建作品的口径）。
    """
    if not isinstance(constraint, dict):
        return ""
    lines: list[str] = []
    rules = constraint.get("rules") or []
    if isinstance(rules, list) and rules:
        lines.append(f"【文风：{constraint.get('tone') or constraint.get('style_pack_id') or ''}】")
        lines.extend(f"- {str(item).strip()}" for item in rules if str(item).strip())
    params = constraint.get("params") or {}
    # 声音家族参数与文风包 params 合成唯一数值口径：prompt 里只出现一份区间，
    # 不再同时打印「可核对参数」和「声音家族」两套打架的数字。
    has_vector = False
    try:
        from app.services.style_families import family_for_pack, resolve_voice_vector

        family = family_for_pack(str(constraint.get("style_pack_id") or ""))
        vector = resolve_voice_vector(
            str(constraint.get("style_pack_id") or ""), params, constraint.get("voice_vector"),
        )
        if family and vector:
            readable = ", ".join(f"{key}={_fmt_pack_value(value)}" for key, value in vector.items())
            lines.append(f"【声音家族：{family.get('name')}（唯一数值口径）】{readable}")
            has_vector = True
    except Exception:
        pass
    if isinstance(params, dict) and params:
        # 只有真的输出了家族向量时，才从可核对参数里去掉重复项；否则会把唯一数值丢掉
        muted = {"dialogue_ratio", "simile_per_1000"} if has_vector else set()
        other_params = {
            key: value for key, value in params.items()
            if key not in muted
        }
        if other_params:
            readable = ", ".join(f"{key}={_fmt_pack_value(value)}" for key, value in other_params.items())
            lines.append(f"【可核对参数】{readable}")
    tuning_rules = constraint.get("tuning_rules") or []
    if isinstance(tuning_rules, list) and tuning_rules:
        lines.append("【作者手感微调（后续章节优先执行）】")
        lines.extend(f"- {str(item).strip()}" for item in tuning_rules if str(item).strip())
    platform_params = constraint.get("platform_params") or {}
    if isinstance(platform_params, dict) and platform_params:
        readable = ", ".join(f"{key}={_fmt_pack_value(value)}" for key, value in platform_params.items())
        platform = constraint.get("platform") or constraint.get("platform_pack_id") or ""
        lines.append(f"【目标平台：{platform}】{readable}")
    return "\n".join(lines)


def _style_sources(
    constraint: dict | None,
    style_layer: str,
    *,
    scene_hint: str = "",
    genre: str = "",
) -> tuple[str, str]:
    """返回建书文风包的 tone/profile；style_layer 只作为最后追加的主模板。

    旧逻辑：选模板就清空建书包，导致「文风包参数」在契约里也消失，
    实际写作只剩模板正文。现在只把模板当“最后优先级”，建书包仍作为
    参考参数保留；生成提示词中模板附在最后，冲突时模板优先。
    """
    if not isinstance(constraint, dict):
        return "", ""
    style_note = str(constraint.get("tone") or "").strip()
    profile = constraint.get("style_profile") or {}
    if not isinstance(profile, dict):
        profile = {}
    style_profile = str(profile.get("recipe") or "").strip()
    # 模板存在时仍保留 style pack 的 params/rules 作为可核对参考；
    # 不再返回空值，否则用户建书时选的文风包会静默失效。
    pack_block = _pack_constraint_block(constraint)
    # 原文范例：优先作者贴的样章原文（最直接的声音证据）；没有样章才按当前章场景
    # 挑选声音家族的 1~2 条真人/精校样章作为 few-shot。
    sample_excerpt = str(constraint.get("sample_excerpt") or "").strip()
    if not sample_excerpt:
        extracted = profile.get("extracted")
        if isinstance(extracted, dict):
            sample_excerpt = str(extracted.get("sample_excerpt") or "").strip()
    if sample_excerpt:
        pack_block = (
            f"{pack_block}\n\n【作者样章原文（只学句法/节奏/叙述口吻与对话方式，不照抄情节与句子）】\n"
            f"{sample_excerpt[:1200]}"
        ).strip() if pack_block else (
            f"【作者样章原文（只学句法/节奏/叙述口吻与对话方式，不照抄情节与句子）】\n{sample_excerpt[:1200]}"
        )
    else:
        try:
            from app.services.style_examples import render_example_block
            from app.services.style_families import family_for_pack

            family = family_for_pack(str(constraint.get("style_pack_id") or ""))
            if family:
                example_block = render_example_block(family["id"], scene_hint=scene_hint, genre=genre)
                if example_block:
                    pack_block = f"{pack_block}\n\n{example_block}".strip() if pack_block else example_block
                elif str(family.get("sample_excerpt") or "").strip():
                    fam_excerpt = str(family["sample_excerpt"]).strip()[:600].replace("「", "“").replace("」", "”")
                    fallback_block = f"【声线参考（只学句法节奏与对话方式，不照抄人物与情节）】\n{fam_excerpt}"
                    pack_block = f"{pack_block}\n\n{fallback_block}".strip() if pack_block else fallback_block
        except Exception:
            pass
    if pack_block:
        style_profile = f"{style_profile}\n{pack_block}".strip() if style_profile else pack_block
    return style_note, style_profile


def _load_style_reference(db, story_id: int, chapter_number: int) -> str:
    """选取文风 few-shot 原文：优先人工/导入章节；纯 AI 连写时回退到首章等通过体检的干净前文。"""
    from app.services.chapter_text import html_to_text as _to_text

    # 只取当前章之前的人工/导入章：正在写/改的第 N 章不能拿后续章（已手写或导入）当文风样章，
    # 否则后文剧情会提前泄漏进本章 prompt。
    human = (
        db.query(Chapter.novel_content)
        .filter(
            Chapter.story_id == story_id,
            Chapter.chapter_number < chapter_number,
            Chapter.content_source != "chat",
            Chapter.novel_content.isnot(None),
        )
        .order_by(Chapter.chapter_number.desc())
        .first()
    )
    if human and human[0]:
        sample_text = _to_text(human[0]).strip()
        if len(sample_text) >= 500:
            return sample_text[-1200:]

    if chapter_number <= 1:
        return ""

    # 纯 AI 连续写第 2~10 章时：拿最靠前且无硬模板污染的已写章（如第 1 章）当声音锚点，
    # 防止多章“传话筒式漂移”。只取低模板/低水词章节，绝不把 AI 腔样本喂回后续章节。
    from app.services.quality_metrics import analyze_text

    rows = (
        db.query(Chapter.novel_content)
        .filter(
            Chapter.story_id == story_id,
            Chapter.chapter_number < chapter_number,
            Chapter.novel_content.isnot(None),
        )
        .order_by(Chapter.chapter_number.asc())
        .limit(3)
        .all()
    )
    for row in rows:
        if not row or not row[0]:
            continue
        text = _to_text(row[0]).strip()
        if len(text) < 500:
            continue
        metrics = analyze_text(text)
        if int(metrics.get("template_phrase") or 0) == 0 and float(metrics.get("flavor_per_500") or 0.0) <= 1.2:
            return text[:1000]
    return ""


def _item_excerpts(text: str, item_name: str, *, limit: int = 900) -> str:
    """优先保留道具首次出现及来历/去向原句，避免同名实物被合并。"""
    positions = [match.start() for match in re.finditer(re.escape(item_name), text)]
    if not positions:
        return ""
    cues = (
        "旧", "新", "另一", "另外", "之前", "后来", "以前", "当年", "曾经",
        "保存", "存放在", "放置", "收起", "携带", "取出", "带走", "捡到", "丢失",
        "今晚", "今天", "当时",
    )

    def score(pos: int) -> int:
        excerpt = text[max(0, pos - 110):min(len(text), pos + 270)]
        return sum(cue in excerpt for cue in cues) + bool(re.search(r"[零一二三四五六七八九十\d]+年[前后]", excerpt))

    selected = [positions[0]]
    for pos in sorted(positions[1:], key=lambda pos: (-score(pos), pos)):
        if all(abs(pos - prior) > 150 for prior in selected):
            selected.append(pos)
        if len(selected) == 3:
            break
    snippets: list[str] = []
    for pos in sorted(selected):
        excerpt = text[max(0, pos - 110):min(len(text), pos + 270)].strip()
        if excerpt and not any(excerpt in prior for prior in snippets):
            snippets.append(excerpt)
    return " … ".join(snippets)[:limit]


async def _prior_item_evidence(story_id: int, chapter_number: int, current_body: str) -> str:
    """给语义检查补前文道具原句；按规范化道具名与近期简称检索，不增加 LLM 调用。"""
    if chapter_number <= 1:
        return ""
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.services.entity_aggregator import _load_chapter_facts
    from src.services.alias_resolver.cleaning import build_item_alias_map

    facts = await _load_chapter_facts(
        str(story_id), chapter_end=chapter_number - 1, last_n=6, verified_only=True,
    )
    alias_map = build_item_alias_map(facts)
    names: set[str] = set()
    for fact in facts:
        for event in fact.item_events:
            raw_name = event.item_name.strip()
            canonical = alias_map.get(raw_name, raw_name)
            if len(raw_name) >= 2 and (
                raw_name in current_body
                or canonical in current_body
                or (len(canonical) >= 3 and canonical[-2:] in current_body)
            ):
                names.add(raw_name)
                if canonical:
                    names.add(canonical)
    if not names:
        return ""
    item_names = sorted(names, key=lambda name: (-current_body.count(name), -len(name), name))[:4]
    with SessionLocal() as db:
        chapters = (
            db.query(Chapter.chapter_number, Chapter.novel_content)
            .filter(
                Chapter.story_id == story_id,
                Chapter.chapter_number < chapter_number,
                or_(Chapter.chapter_number == 1, Chapter.chapter_number >= chapter_number - 5),
            )
            .order_by(Chapter.chapter_number)
            .all()
        )
    lines: list[str] = []
    for number, html in chapters:
        text = _html_to_text(html or "")
        for name in item_names:
            excerpt = _item_excerpts(text, name, limit=1000 if number == 1 else 650)
            if not excerpt and len(name) >= 3:
                excerpt = _item_excerpts(text, name[-2:], limit=1000 if number == 1 else 650)
            if excerpt:
                lines.append(f"第{number}章「{name}」：{excerpt}")
    return ("\n【前文同名道具原文（同名实物若已转交/离手须核对取回依据）】\n" + "\n".join(lines))[:4000] if lines else ""


_ITEM_OUT_ACTIONS = (
    "赠予", "转交", "交给", "送给", "留给", "交出", "交付",
    "寄存", "寄放", "押给", "收走", "夺走", "没收",
    "遗失", "丢弃", "毁坏", "损坏", "耗尽", "烧毁", "消失",
)
_ITEM_RETURN_ACTIONS = ("取回", "收回", "归还", "交还", "夺回", "拿回")


async def _prewrite_item_anchor(story_id: int, chapter_number: int, source: str) -> str:
    """写前保留相关道具的持续归属轨迹与全书不可逆毁损/封禁设施约束。"""
    if chapter_number <= 1 or not source.strip():
        return ""
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.services.entity_aggregator import _load_chapter_facts
    from src.services.alias_resolver.cleaning import build_item_alias_map
    from src.services.consistency_service import _facility_root_key, _update_facility_ledger

    # 全量历史切片（chapter_end=N-1）：第1章转交的怀表或第4章炸毁的升降井，
    # 哪怕隔了 8 章以上也必须延续状态，不能因 last_n 滑动窗口过期丢失。
    # Ch1~7 内 last_n=6 已覆盖全部前序章节且与既有窗口契约一致；
    # Ch8 起自动扩窗（上限 200 章），防止 Ch1 转交怀表或 Ch4 炸毁设施在长程连写中滑出窗口。
    history_window = 6 if chapter_number <= 7 else min(chapter_number, 200)
    facts = await _load_chapter_facts(
        str(story_id), chapter_end=chapter_number - 1, last_n=history_window, verified_only=True,
    )
    alias_map = build_item_alias_map(facts)
    events: dict[str, list[tuple[int, str, str, str, str]]] = {}
    custody_state: dict[str, dict] = {}
    facility_ledger: dict[str, dict] = {}

    for fact in sorted(facts, key=lambda f: f.chapter_id):
        if fact.chapter_id < 1:
            continue  # 第 0 章是规划种子，不是已经发生的道具轨迹。
        for ev in getattr(fact, "events", None) or ():
            if (getattr(ev, "narrative_frame", None) or "current") not in ("flashback", "reported", "dream", "planned"):
                _update_facility_ledger(
                    facility_ledger,
                    chapter_id=fact.chapter_id,
                    text=f"{getattr(ev, 'summary', '') or ''}；{getattr(ev, 'evidence', '') or ''}",
                    evidence=getattr(ev, "evidence", "") or "",
                )
        for loc in getattr(fact, "locations", None) or ():
            if getattr(loc, "description", None):
                _update_facility_ledger(
                    facility_ledger,
                    chapter_id=fact.chapter_id,
                    text=f"{getattr(loc, 'name', '') or ''}{loc.description or ''}",
                )
        for event in fact.item_events:
            raw_name = (event.item_name or "").strip()
            name = alias_map.get(raw_name, raw_name)
            if len(name) < 2:
                continue
            action = " ".join((event.action or "").split())[:12]
            actor = " ".join((getattr(event, "actor", None) or "").split())[:20]
            recipient = " ".join((getattr(event, "recipient", None) or "").split())[:20]
            description = " ".join((event.description or "").split())[:95]
            if description:
                events.setdefault(name, []).append((fact.chapter_id, action, actor, recipient, description))
            st = custody_state.setdefault(name, {
                "origin_owner": actor,
                "current_holder": actor,
                "transferred": False,
                "returned_chapter": 0,
                "last_chapter": fact.chapter_id,
                "last_action": action,
                "last_desc": description,
            })
            st["last_chapter"] = fact.chapter_id
            st["last_action"] = action
            if description:
                st["last_desc"] = description
            if recipient:
                if st["transferred"] and (
                    recipient == st["origin_owner"] or action in _ITEM_RETURN_ACTIONS
                ):
                    st["current_holder"] = recipient
                    st["transferred"] = False
                    st["returned_chapter"] = fact.chapter_id
                else:
                    st["current_holder"] = recipient
                    st["transferred"] = True
            elif action in _ITEM_OUT_ACTIONS:
                st["current_holder"] = "他处/已离手"
                st["transferred"] = True
            elif action in _ITEM_RETURN_ACTIONS and actor:
                if st["transferred"]:
                    st["returned_chapter"] = fact.chapter_id
                st["current_holder"] = actor
                st["transferred"] = False

    direct = {
        name for name in events
        if name in source or (len(name) >= 3 and name[-2:] in source)
    }
    transferred_active = {
        name for name, st in custody_state.items()
        if st["transferred"] or (st["returned_chapter"] >= max(1, chapter_number - 2))
    }
    focus_names = direct | transferred_active
    lines: list[str] = ["相关道具与设施硬约束（已交出物品未写出取回经过前主角身上绝无此物；已归还/发射的勿重演；已毁封设施不得直接使用）："]

    if focus_names:
        related = [
            name for name in events
            if any(name in matched or matched in name for matched in focus_names)
        ][:5]
        for name in related:
            chapter, action, _actor, recipient, description = events[name][0]
            st = custody_state.get(name) or {}
            holder = st.get("current_holder") or recipient
            if st.get("transferred") and holder:
                holder_tag = f"→{holder}【当前在{holder}处/离手】"
            elif st.get("returned_chapter") == chapter_number - 1 and holder:
                holder_tag = f"→{holder}【上一章已交还，勿在本章重复递还】"
            elif recipient:
                holder_tag = f"→{recipient}"
            else:
                holder_tag = ""
            line = f"- {name}（第{chapter}章{action}{holder_tag}）：{description}"
            if sum(map(len, lines)) + len(line) > 720:
                break
            lines.append(line)
        for name in related:
            if len(events[name]) < 2:
                continue
            chapter, action, _actor, recipient, description = events[name][-1]
            st = custody_state.get(name) or {}
            holder = st.get("current_holder") or recipient
            if st.get("transferred") and holder:
                holder_tag = f"→{holder}【当前在{holder}处/离手】"
            elif st.get("returned_chapter") == chapter and holder:
                holder_tag = f"→{holder}【已交还{holder}】"
            elif recipient:
                holder_tag = f"→{recipient}"
            else:
                holder_tag = ""
            line = f"- {name}（第{chapter}章{action}{holder_tag}）：{description}"
            if sum(map(len, lines)) + len(line) > 720:
                break
            lines.append(line)

    if facility_ledger:
        ranked_facilities = sorted(
            facility_ledger.values(),
            key=lambda st: (
                bool(st["name"] in source or _facility_root_key(st["name"]) in source),
                st["chapter"],
            ),
            reverse=True,
        )
        for st in ranked_facilities[:3]:
            line = (
                f"- 设施限制·{st['name']}（第{st['chapter']}章已毁坏/封禁/停运，未经修复开启不得正常使用）："
                f"{st['summary']}"
            )
            if sum(map(len, lines)) + len(line) > 950:
                break
            lines.append(line)

    return "\n".join(lines) if len(lines) > 1 else ""


def _render_world_rule_evidence(
    bp: dict, bible: dict, *, chapter_number: int | None = None,
) -> str:
    """保留作者的固定世界规则原文；蓝图有规则时以最新蓝图为准，并过滤未到触发章的未来规则。"""
    from app.services.planning_guard import filter_rule_by_chapter

    blueprint_rules = bp.get("rules")
    source = "蓝图" if isinstance(blueprint_rules, list) and blueprint_rules else "故事圣经"
    raw = blueprint_rules if source == "蓝图" else bible.get("world_rules")
    if not isinstance(raw, list):
        return ""
    lines: list[str] = []
    total = 0
    for value in raw:
        rule = filter_rule_by_chapter(value.strip() if isinstance(value, str) else "", chapter_number)
        if not rule or rule in lines or total + len(rule) > 4000:
            continue
        lines.append(rule)
        total += len(rule)
    if not lines:
        return ""
    return f"\n# 作者固定世界规则（{source}原文；与正文冲突时报告疑似矛盾）\n" + "\n".join(
        f"- {rule}" for rule in lines
    )


def _world_rule_evidence(story_id: int) -> str:
    try:
        from app.services.blueprint_service import get_story_blueprint
        from app.services.story_service import get_story_bible

        with SessionLocal() as db:
            bp = get_story_blueprint(db, story_id) or {}
            bible = get_story_bible(db, story_id) or {}
        return _render_world_rule_evidence(bp, bible)
    except Exception as exc:
        logger.warning("固定世界规则读取失败 story=%s: %s", story_id, exc)
        return ""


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
        content_version = chapter.content_version if chapter else 0
        story = db.get(Story, ctx.deps.story_id)
        if not story:
            raise NotFound("作品不存在。")
        # 风格层模板（prompt_templates）：作品选中的模板注入正文生成
        style_layer = ""
        style_template_active = False
        if story.style_template_id:
            tpl = db.get(PromptTemplate, story.style_template_id)
            if tpl is not None:
                style_layer = (tpl.content or "").strip()
                style_template_active = bool(style_layer)
        # 大纲中该章的节点文本（叶子顺序=章节号）→ 章名 + 概要（可为空）
        leaf_texts = _leaf_texts(parse_outline(story.plots))
        node_text = leaf_texts[chapter_number - 1] if len(leaf_texts) >= chapter_number else ""
        node_name, summary = _split_chapter_node(node_text)
        # 大纲外新章（尚未创建）也允许规划：章名取自大纲节点，规划不依赖章节已存在
        title = (chapter.title if chapter else None) or node_name or f"第{chapter_number}章"
        style_note = ""
        style_profile = ""
        style_pack_id = ""
        parsed_constraint: dict | None = None
        genre = story.genre or ""
        audience = story.audience or ""
        if story.style_constraint:
            from app.services.style_constraint_schema import parse_constraint

            parsed = parse_constraint(story.style_constraint)
            if parsed:
                parsed_constraint = parsed
                style_pack_id = str(parsed.get("style_pack_id") or "")
        # 文风基准（统计指纹）：没有就地从该书已有章节自动建一次。
        # 与 style_profile（LLM 写的自然语言配方）互补——配方说「怎么写」，
        # 指纹给「句长/对话密度/标点习惯」这些可核对的数。
        style_baseline = ""
        try:
            from app.services.style_baseline import baseline_for_prompt

            style_baseline = baseline_for_prompt(db, story)
        except Exception as exc:
            logger.warning("文风基准构建失败（不影响写作）: %s", exc)

        # 文风 few-shot：优先作者手写/导入章；纯 AI 连写时取前面通过体检的干净章节稳住声音。
        style_reference = ""
        try:
            style_reference = _load_style_reference(db, ctx.deps.story_id, chapter_number)
        except Exception as exc:
            logger.warning("文风 few-shot 取样失败（不影响写作）: %s", exc)
        prev = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == ctx.deps.story_id,
                Chapter.chapter_number == chapter_number - 1,
            )
            .first()
        )
        from app.services.chapter_status import chapter_statuses

        prev_written = prev and chapter_statuses(db, [prev])[chapter_number - 1] == "written"
        prev_text = _html_to_text(prev.novel_content or "") if prev_written else ""
        prev_ending = prev_text[-1500:]
        prev_excerpt = prev_text if len(prev_text) <= 12000 else prev_text[:6000] + "\n【中段省略】\n" + prev_text[-6000:]
        prev_content_version = prev.content_version if prev else 0
        # 跨章重复检测用：最近 3 章完整原文（不截中段），不只盯上一章；不进 prompt 预算。
        previous_chapter_texts: list[str] = []
        try:
            older = (
                db.query(Chapter.id, Chapter.chapter_number, Chapter.content_version, Chapter.novel_content)
                .filter(
                    Chapter.story_id == ctx.deps.story_id,
                    Chapter.chapter_number >= max(1, chapter_number - 3),
                    Chapter.chapter_number < chapter_number,
                    Chapter.novel_content.isnot(None),
                )
                .order_by(Chapter.chapter_number.asc())
                .all()
            )
            recent = chapter_statuses(db, older)
            for row in older:
                if recent[row.chapter_number] != "written":
                    continue
                text = _html_to_text(row.novel_content or "")
                if not text.strip():
                    continue
                previous_chapter_texts.append(
                    text if len(text) <= 20000 else text[:10000] + "\n【中段省略】\n" + text[-10000:]
                )
        except Exception as exc:  # noqa: BLE001 重复检测降级不影响写作
            logger.warning("前文章节读取失败（跨章重复检测降级）: %s", exc)
        from app.services.chapter_text import detect_dominant_quote_corner

        quote_prefer_corner: bool | None = None
        if chapter_number > 1:
            first_ch = (
                db.query(Chapter.novel_content)
                .filter(
                    Chapter.story_id == ctx.deps.story_id,
                    Chapter.chapter_number == 1,
                    Chapter.novel_content.isnot(None),
                )
                .first()
            )
            anchor_quote_sample = _html_to_text(first_ch[0]) if first_ch and first_ch[0] else prev_text
            quote_prefer_corner = detect_dominant_quote_corner(anchor_quote_sample)
        elif style_reference:
            quote_prefer_corner = detect_dominant_quote_corner(style_reference)
        # 交付契约的数据源（零 LLM）：蓝图 + 圣经。审计发现很多要求「告诉了写手却不检查」
        # 或「检查了却没告诉」（钩子/禁止提前/出场纪律/视角），契约把两边统一成一份清单。
        from app.services import blueprint_service
        from app.services.story_service import get_story_bible

        bp = blueprint_service.get_story_blueprint(db, ctx.deps.story_id) or {}
        bible = get_story_bible(db, ctx.deps.story_id) or ""
        # plots 决定章节结构/标题；蓝图 chapter.story 是作者可单独修改的详细剧情。
        # 写手的主任务必须用最新 story，不能让旧 plots 概要与新蓝图同时下达冲突指令。
        from app.services.chapter_contract import _chapter_node

        chapter_story = str(_chapter_node(bp, chapter_number).get("story") or "").strip()
        if chapter_story:
            summary = chapter_story
        if parsed_constraint is not None:
            style_note, style_profile = _style_sources(
                parsed_constraint,
                style_layer,
                scene_hint=f"{title}\n{summary}",
                genre=genre,
            )

    # 写前锚点：蓝图主菜 → 图谱配菜 → 圣经基线 → 材料 → 冷启动种子。
    # 配额化（互不挤占）：蓝图+图谱 65%（其中蓝图在前）、圣经 20%、材料 15%。
    final_guard = ""
    if leaf_texts and chapter_number == len(leaf_texts):
        from app.services.final_chapter_review import final_chapter_guard

        final_guard = final_chapter_guard(summary)
    anchor_parts: list[tuple[str, float]] = []
    if final_guard:
        anchor_parts.append((final_guard, 0.12))
    protagonist_name, bible_anchor = await _build_bible_anchor(ctx.deps.story_id, chapter_number)
    craft_anchor = await _build_craft_anchor(ctx.deps.story_id, chapter_number)
    anchor_core, graph_anchor = await _build_writing_anchors(
        ctx.deps.story_id, summary, prev_ending, protagonist_name, chapter_number
    )
    try:
        item_anchor = await _prewrite_item_anchor(
            ctx.deps.story_id, chapter_number, f"{summary}\n{prev_ending}",
        )
    except Exception as exc:
        logger.warning("写前道具轨迹读取失败 story=%s ch=%s: %s", ctx.deps.story_id, chapter_number, exc)
        item_anchor = ""
    # A/B 实验观测件：记录锚点构成；B 组旗标命中 → 图谱两段置空（蓝图/圣经/材料保留）
    from app.services import ab_memory

    if ab_memory.memory_cut_enabled(ctx.deps.story_id):
        ab_memory.log_event(
            ctx.deps.story_id, "anchors_cut", chapter=chapter_number,
            core_len=len(anchor_core), graph_len=len(graph_anchor),
            bible_len=len(bible_anchor), craft_len=len(craft_anchor),
        )
        anchor_core, graph_anchor, item_anchor = "", "", ""
    # 两段各自配额（原合计 0.65 不变，所以蓝图/圣经/材料三档不受影响）：
    # 核心段（未收伏笔+活跃冲突）单独保底 —— 它排在图谱段内部时，
    # 满载情况下仍会被砍掉（2026-09-20 对抗审查 + 自测确认）。
    if anchor_core:
        anchor_parts.append((anchor_core, 0.15))
    if item_anchor:
        anchor_parts.append((item_anchor, 0.15))
    if graph_anchor:
        anchor_parts.append((graph_anchor, 0.35 if item_anchor else 0.50))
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
    ab_memory.log_event(
        ctx.deps.story_id, "anchors_built", chapter=chapter_number,
        anchors_len=len(anchors), parts=[n for n, _ in anchor_parts],
    )

    from app.services.chapter_contract import build_chapter_contract, key_chapter_numbers
    from app.services.canon_names import build_canon_snapshot

    from ._guard import _requested_word_target
    target_words = _requested_word_target(ctx.deps.user_message)
    if target_words is None:
        target_words = await _bible_word_count(ctx.deps.story_id)
    canon = build_canon_snapshot(bp, bible)
    contract = build_chapter_contract(
        story_id=ctx.deps.story_id,
        chapter_number=chapter_number,
        bp=bp,
        bible=bible,
        story=story,
        target_words=target_words,
        canon=canon,
        style_template_active=style_template_active,
    )

    return {
        "story": story,
        "contract": contract,
        "canon_version": canon.version,
        # 关键章（卷首/卷末）：Tier B 语义检查的触发依据之一，蓝图派生、零成本
        "key_chapters": key_chapter_numbers(bp),
        "target_words": target_words,
        "content_version": content_version,
        "title": title,
        "summary": summary,
        "style_note": style_note,
        "style_pack_id": style_pack_id,
        "style_profile": style_profile,
        "style_layer": style_layer,
        "style_baseline": style_baseline,
        "style_reference": style_reference,
        "genre": genre,
        "audience": audience,
        "prev_ending": prev_ending,
        "prev_source_excerpt": prev_excerpt,
        "previous_chapter_texts": previous_chapter_texts,
        "prev_content_version": prev_content_version,
        "protagonist_name": protagonist_name,
        "quote_prefer_corner": quote_prefer_corner,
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
