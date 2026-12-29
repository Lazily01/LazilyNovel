"""v2 章节写作流水线。

设计要点：
1. 写前短细纲：3~6 条可编辑要点（原目标 / 前文完成 / 时点约束 / 行动转折 / 结尾状态 / 避让提示），
   替代刚性 16 字段 JSON 节拍卡作为主要写作计划；明确区分「计划 ≠ 已发生事实」。
2. 精简规则单次直出：固定系统提示词控制在 1,000 字以内，移除机械百分比/比喻上限/强制拆段
   等 Goodhart 指标；文风仅负责表达质感，不改动事实走向；未来预告仅用于审稿。
3. 分阶段思考：尊重端点能力，在规划 / 初稿 / 审稿 / 修订环节默认允许端点按自身策略思考
   （由 text_model._apply_thinking_policy 兜底兼容不支持思考参数的端点）。
4. 举证式审稿与单段 Diff：仅排查事实/因果/状态/承接/重复回演等客观问题，强制附带原文引用
   并做逐字校验；修订只生成目标段落的最小 before/after 候选，不自动覆盖作者正文。
"""
from __future__ import annotations

import re
import uuid
from collections.abc import AsyncGenerator, Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services import scene_draft
from app.services.chapter_status import chapter_statuses, draft_notice
from app.services.blueprint_service import (
    extract_chapter_card,
    format_chapter_card_for_prompt,
    get_story_blueprint,
)
from app.services.blueprint_service._schema import _contract_chapters
from app.services.chapter_text import (
    count_draft_words,
    dedup_repeated_paragraphs,
)
from app.services.continuity import check_continuity, future_locations, snapshot, state_evidence
from app.services.story_progress import planning_notes
from app.services.chapter_v2_state import compute_prose_sha256
from app.services.prose_hygiene_lint import build_prewrite_freshness_memo
from app.services.chapter_writer import _strip_code_fence
from app.services.outline_service import parse_outline
from app.services.story_service import get_bible_word_count, get_story_bible
from app.services.text_model import (
    LONG_FORM_MAX_TOKENS,
    EmptyModelResponse,
    TextModelConfig,
    complete_chat,
    stream_with_system,
)
from app.utils.llm_json import LLMJSONParseError, parse_llm_json
from shared.models.chapter import Chapter
from shared.models.story import Story
from shared.plain_text import html_to_plain

logger = get_logger("services.chapter_v2_pipeline")

SHORT_OUTLINE_TAGS = (
    "原目标",
    "前文完成",
    "时点约束",
    "行动转折",
    "结尾状态",
    "避让提示",
)

# 精简写手系统提示词（控制在 ~600 字，无硬百分比/强制拆段/机械句式配额）
_SLIM_WRITER_SYSTEM = """你是一位成熟的中文长篇小说作者。请根据给定材料，一次性写出自然流畅、有画面感与人物呼吸感的完整章节正文。

遵循顺序（冲突时前者优先）：
1. 作者的明确要求与已发生的前文事实（不得推翻前文时间线、伤情、道具归属与已知信息）；
2. 本章设计卡与写前短细纲（推进目标与必须避让的内容）；
3. 人物设定、世界规则与主视角边界；
4. 文风提示（仅影响叙述口吻、用词和节奏，不得改变情节走向、因果或人物选择）。

边界要求：
- 未明确给出的真相保持未知。让欲望与顾虑影响人物选择，口癖和习惯动作只作低频参考，非必要不写。
- 「写前短细纲」是写作计划，不等于已经发生过的前情；前文已完成的事不要换个说法再演一遍。

写好小说的 6 条底线：
1. 直接进入场景与行动，让人物的选择、停顿和具体细节带出情绪，少做旁白总结和说教式拔高。
2. 对白贴合人物身份与当下算盘，用说话推进冲突或试探信息，不让角色站着背设定。
3. 叙述自然克制，句子长短有变化；少堆砌刻意比喻，少重复同一生理反应或环境意象。自然段多数控制在 1~4 句，避免动辄超过 200 字的密实大段（不必强行一句一段）。
4. 一章聚焦 1~2 个核心物件或动作线索呼应，不临时塞入功能重复的新道具；场景切换后不再把上一空间的物件写进当前空间，随身道具须与前文一致，不凭空摸出未交代的物件；结尾落在一个具体动作、选择或未解悬念上，不画蛇添足另开新谜团。
5. 严格守住本章主视角与信息权限，不要跳进别人心里替对方剧透秘密。
6. 只输出小说正文：中文双引号“”，自然段落之间空一行，不要输出标题、小标题、字数统计或元说明。"""

_SHORT_OUTLINE_SYSTEM = """你是长篇小说的章前策划编辑。请基于章节蓝图、前文正文、本章边界与作者补充要求，拟定一份「写前短细纲」。

只输出 JSON 对象，格式如下，不要 markdown 代码块或额外说明：
{
  "items": [
    {"tag": "原目标", "text": "一句朴素具体的话"},
    {"tag": "前文完成", "text": "前文已发生、本章勿重演或须承接的事"},
    {"tag": "时点约束", "text": "本章起止时间、地点与在场人物限制"},
    {"tag": "行动转折", "text": "本章核心冲突推进与关键转折"},
    {"tag": "结尾状态", "text": "本章落点与人物处境变化"}
  ]
}

规则：
- 总条数 3~6 条，最多不超过 6 条；tag 只能从：原目标、前文完成、时点约束、行动转折、结尾状态、避让提示 中选择。
- 每条 text 控制在 1 句具体表述内，直接写清要发生的动作、变化或边界；不写空泛创作口号。
- 落实三问：哪项前因引出本场阻力？当事人如何选择并承担代价？结果如何改变处境？将答案分别落在原目标、行动转折、结尾状态里，首章可从困境起笔。
- 严格区分「计划」与「已发生事实」；没有前文（第 1 章）时可省略「前文完成」，改为「避让提示」提醒勿提前剧透后章。"""

_BRANCH_IDEAS_SYSTEM = """你是长篇小说的剧情策划编辑。请基于本章目标、前文状态、长期记忆与防剧透边界，给出 3 条差异明显的本章走向推演方案（低成本试错，帮助作者拍板后再起草）。

只输出 JSON 对象，不要 markdown 代码块或额外解释：
{
  "branches": [
    {
      "label": "方案短名（不超过 10 字）",
      "summary": "一句概括推进路线（不超过 50 字）",
      "twist": "核心阻力或转折点（不超过 45 字）",
      "ending_hook": "章末停在哪个具体动作/悬念（不超过 45 字）",
      "risk": "若走这条线最需留心的坑（不超过 40 字）",
      "bullets": [
        {"tag": "原目标", "text": "一句具体要点"},
        {"tag": "行动转折", "text": "一句具体要点"},
        {"tag": "结尾状态", "text": "一句具体要点"}
      ]
    }
  ]
}

要求：
- 务必输出恰好 3 个方案对象，不得只给 1~2 个；3 条方案在切入角度、阻力来源或信息释放节奏上必须明显不同（例如：正面对撞 / 侧面试探 / 意外插曲），但都必须守住本章设计卡、前文事实与后续章防剧透边界；
- 每条路线写清起因、选择与后果，改变解决方式或代价。每条 bullets 控制在 3~5 条，tag 只能从：原目标、前文完成、时点约束、行动转折、结尾状态、避让提示 中选择。"""

_LENGTH_ADJUST_SYSTEM = """你是克制的中文小说文字编辑。作者觉得本章偏短或偏长，请只做局部增补或精简，**不要推翻情节走向、人物选择、因果链或章末钩子，不要新增未规划的重大道具/秘密/角色**。

只输出 JSON 对象，不要 markdown 代码块或解释：
{
  "before": "待调整的原文片段（如为整章增补/精简，必须是待调整正文中逐字存在的完整连续段落）",
  "after": "调整后的对应文本（多段用空行 \\n\\n 分隔）",
  "note": "一句话说明调整位置与做法"
}

要求：
- expand（偏短扩写）：挑选 1~2 个原本写得过于简略的关键交锋或观察场景，补入具体的动作停顿、环境交互和有来有回的对白，不靠空泛形容词或回忆凑字数；
- trim（偏长精简）：挑选 1~2 段明显啰嗦的旁白复述、重复解释或无效寒暄，收束成干脆的动作与对话，保留全部事实线索。
- before 必须是输入正文里逐字存在的连续原段，绝不编造不存在的文字。"""

_EVIDENCE_REVIEW_SYSTEM = """你是严谨的中文小说连续性审稿编辑。请只审查**客观问题**，绝对不要做纯文风打分，不要挑剔比喻数量、对话占比、句长或用词喜好。

只检查以下 5 类客观问题：
- continuity：与前文原文、时间线、地点、伤情、道具去向/归属相矛盾；
- character：人物知情越界（知道了不该知道的事）或行为状态无依据突变；
- blueprint：遗漏本章明确要求的核心目标，或触犯避让项/提前剧透后续章内容；
- recap：把前文已经演完的动作/对话在本章又重新演了一遍；
- logic：本章内部出现明显因果断裂、动作先后倒置、同一物品同时出现在两处、场景切换后的空间错位（如钻进室内后又凭空触及室外物件）或未交代来历的新道具突然出现，**或数字/年限/日期/系统状态前后自相矛盾**（例如前文写“干了七年”，后文档案写“三年前入职”；或登录界面已显示个人缩写/信息，后文却说“系统里查无此人/没有任何记录”）。

只输出 JSON 对象，不要 markdown 代码块或解释：
{
  "summary": "一句简短审稿结论",
  "findings": [
    {
      "category": "continuity|character|blueprint|recap|logic",
      "severity": "error|warning",
      "title": "问题短标题（不超过 16 字）",
      "quote": "从【待审正文】中逐字复制的连续原句（用于编辑器定位，必须原文存在）",
      "description": "说明哪里矛盾或越界（引用前文依据或本章另一处原句数字时写明依据）",
      "suggestion": "最小修改方向（不动其他段落）"
    }
  ]
}

严格要求：
- 按动作顺序追踪唯一道具的数量、持有者和容器，核对穿脱衣物、伤势、能力次数与冷却、人物性别与人称代词（例如“他”与“小丫头”混用），注意同称呼的不同身份。仅提及地点不等于已经进入。
- 同时核查道具功能与物理常识是否自相矛盾（例如前文刚说某物“不是锁具”，后文又问“它开的是什么”；或说“复印件上的潮气盐渍与原件完全相同”）。
- 核对原始单据/信件/档案文字是否误带上帝视角（如当年的修理单上不可能写“五年前，案发前一周”），以及编号/密码位数前后是否一致（如“0317”前文说“三个字”，后文又说“四个数字”）。
- 核对时必须把本章内出现的年限、日期、年龄、数量和系统规则相互对照一遍；即使悬疑题材里也许能强行圆成“异常”，只要正文没有明确点破是刻意异常，仍应标为 warning 附原句提醒作者核对。
- 若上下文提供了【道具与设施硬约束】【待回收伏笔】或【知情边界】，请重点核查：① 离手道具是否在无取回过程时重新出现在角色手中；② 读者已知或蓝图未揭示的信息是否被视角角色提前当成已知；③ 声称已回收的伏笔是否真有对应动作/证据落地。
- 每条 finding 都必须给出能在【待审正文】里逐字找到的原句作为 quote；找不到确凿原文证据的问题不要编造。
- 如果确实没有客观问题，findings 返回空数组 []。"""

_REFINE_PARAGRAPH_SYSTEM = """你是中文小说修稿编辑。请根据审稿意见，修改给出的【待修改段落】，修复其中指出的客观矛盾/越界/重复回演问题。

同时检查紧邻的【前一段】与【后一段】：
- 只有当它们是直接承接、复述或强调被修改那句话的短句/残句，单改主段会留下矛盾或悬空尾巴时（例如主段删去了“和她几乎一样”，下一段仍是“不是像。是几乎一样。”），才把对应相邻段一并纳入修订；
- 否则保持前后段不动。

只输出 JSON 对象（不要 markdown 代码块或额外解释）：
{
  "include_prev": false,
  "include_next": false,
  "after": "修改后的段落纯文本（如包含多个自然段，用空行 \\n\\n 分隔）"
}

要求：
1. 尽量保持原文口吻、叙述节奏和篇幅，只做解决该问题所需的最小改动；
2. 不得引入与前文或参考上下文冲突的新事实；
3. 若 include_prev/include_next 为 true，after 必须完整写出纳入后的全部内容；不要把未纳入的邻段写进 after。"""


def _bounded_thinking_extra(cfg: TextModelConfig, budget_tokens: int) -> dict | None:
    """按已探测的端点能力下发有上限思考参数，绝不自动猜参数或升档。

    优先使用 OpenAI 兼容的 ``reasoning_effort="low"``（实测在主流兼容网关上收敛更稳、
    不易出现接受 budget_tokens 却仍无上限长思考的超时问题）。
    """
    caps = getattr(cfg, "capabilities", None)
    if not isinstance(caps, dict):
        return None
    if caps.get("reasoning_effort_supported") is True:
        return {"reasoning_effort": "low"}
    if caps.get("thinking_enabled_ok") is True and caps.get("reasoning_budget_supported") is not False:
        return {"thinking": {"type": "enabled", "budget_tokens": int(budget_tokens)}}
    return None


async def _complete_with_bounded_thinking(
    messages: list[dict[str, str]],
    cfg: TextModelConfig,
    *,
    timeout: int,
    max_tokens: int,
    budget_tokens: int,
    respect_cfg_effort: bool = True,
) -> str:
    """带自动降级的有上限思考调用。

    - 若调用方未显式关闭 ``respect_cfg_effort`` 且任务配置了 ``cfg.reasoning_effort``
      （off/low/medium/high），优先尊重用户在「任务与偏好」中选择的思考档位；
    - 未探测端点（reasoning_effort_supported 与 thinking_enabled_ok 均为 None）若因
      无上限思考导致 EmptyModelResponse 或超时，自动回退一次关思考（不可关思考的模型
      回退 reasoning_effort='low' 并抬高输出预算），避免普通用户忘记点「探测」直接报错。
    """
    from app.services.text_model import reasoning_extra_for_effort, reasoning_headroom, resolve_reasoning_effort

    raw_eff = str(getattr(cfg, "reasoning_effort", None) or "").strip().lower() if respect_cfg_effort else ""
    if raw_eff and raw_eff != "auto":
        resolved = resolve_reasoning_effort(cfg, raw_eff)
        if resolved == "off":
            return await complete_chat(
                messages,
                cfg,
                timeout=timeout,
                max_tokens=max_tokens,
                disable_reasoning=True,
            )
        extra_eff = reasoning_extra_for_effort(cfg, resolved)
        eff_max = max(max_tokens, max_tokens + reasoning_headroom(resolved))
        eff_timeout = max(timeout, 180 if resolved == "high" else (150 if resolved == "medium" else timeout))
        return await complete_chat(
            messages,
            cfg,
            timeout=eff_timeout,
            max_tokens=eff_max,
            extra_body=extra_eff,
            disable_reasoning=False,
        )

    caps = getattr(cfg, "capabilities", None)
    caps_dict = caps if isinstance(caps, dict) else {}
    extra = _bounded_thinking_extra(cfg, budget_tokens)
    probed_thinking = (
        caps_dict.get("reasoning_effort_supported") is not None
        or caps_dict.get("thinking_enabled_ok") is not None
    )
    eff_max = max_tokens if caps_dict.get("disable_thinking") is not False else max(max_tokens, 6144)
    try:
        return await complete_chat(
            messages,
            cfg,
            timeout=timeout,
            max_tokens=eff_max,
            extra_body=extra,
            disable_reasoning=False,
        )
    except (EmptyModelResponse, TimeoutError, UpstreamError):
        if probed_thinking:
            raise
        if caps_dict.get("disable_thinking") is not False:
            logger.info("未探测端点 %s 思考模式异常，自动回退关思考重试", getattr(cfg, "model", ""))
            return await complete_chat(
                messages,
                cfg,
                timeout=timeout,
                max_tokens=eff_max,
                disable_reasoning=True,
            )
        logger.info("未探测端点 %s 思考模式异常，自动回退 reasoning_effort=low 重试", getattr(cfg, "model", ""))
        return await complete_chat(
            messages,
            cfg,
            timeout=timeout,
            max_tokens=max(eff_max, 6144),
            extra_body={"reasoning_effort": "low"},
            disable_reasoning=False,
        )


def _strip_quota_lines(style_text: str) -> str:
    """剔除旧文风文本里的硬数值配额行（如 dialogue_ratio=...），只留自然语言表达指引。"""
    if not style_text:
        return ""
    kept: list[str] = []
    for raw_line in style_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if any(
            marker in line
            for marker in (
                "dialogue_ratio=",
                "simile_per_1000=",
                "body_reaction_per_1000=",
                "paragraph_len_median=",
                "short_para_ratio=",
                "唯一数值口径",
                "【可核对参数】",
                "【目标平台：",
            )
        ):
            continue
        kept.append(raw_line)
    return "\n".join(kept).strip()


def _extract_outline_leaf(story: Story, chapter_number: int) -> tuple[str, str]:
    """从 Story.plots 提取指定章的 (标题, 摘要)。"""
    try:
        from app.services.conversation_tools.textutils import _leaf_texts, _split_chapter_node

        leaves = _leaf_texts(parse_outline(story.plots))
        node_text = leaves[chapter_number - 1] if 0 < chapter_number <= len(leaves) else ""
        return _split_chapter_node(node_text)
    except Exception:  # noqa: BLE001 大纲异常不阻塞写作
        return "", ""


def _find_blueprint_neighbors(bp: dict, chapter_number: int, length_type: str) -> tuple[dict, dict | None, list[dict]]:
    """返回 (当前章节点, 上一章节点, 后 5 章节点列表)。"""
    flat: list[dict] = []
    for act in (bp or {}).get("acts") or []:
        if not isinstance(act, dict):
            continue
        for node in _contract_chapters(act, length_type):
            if isinstance(node, dict) and node.get("number") is not None:
                flat.append(node)
    flat.sort(key=lambda item: int(item.get("number") or 0))
    cur = next((n for n in flat if int(n.get("number") or 0) == chapter_number), {})
    prev_node = next((n for n in flat if int(n.get("number") or 0) == chapter_number - 1), None)
    upcoming = [
        n for n in flat
        if chapter_number < int(n.get("number") or 0) <= chapter_number + 5
    ]
    return cur, prev_node, upcoming


def _normalize_sample_quotes(text: str) -> str:
    """将范例中的直角引号统一转为中文双引号“”，避免和正文引号规范冲突。"""
    return (text or "").replace("「", "“").replace("」", "”")


def _build_style_expression_note(
    db: Session,
    story: Story,
    *,
    scene_hint: str = "",
    genre: str = "",
) -> str:
    """组装文风提示（无硬百分比配额；无自定义样章时回退注入声音家族真人/精校范例）。"""
    parts: list[str] = []
    if story.style_template_id:
        from app.models.prompt_template import PromptTemplate

        tpl = db.get(PromptTemplate, story.style_template_id)
        if tpl and (tpl.content or "").strip():
            parts.append((tpl.content or "").strip()[:1200])
    if story.style_constraint:
        from app.services.style_constraint_schema import parse_constraint
        from app.services.style_fingerprint import calibration_anchor_text

        parsed = parse_constraint(story.style_constraint) or {}
        tone = str(parsed.get("tone") or "").strip()
        if tone:
            parts.append(f"基调：{tone}")
        rules = parsed.get("rules") or []
        if isinstance(rules, list) and rules:
            cleaned = [str(r).strip() for r in rules if str(r).strip()][:5]
            if cleaned:
                parts.append("表达倾向：" + "；".join(cleaned))
        tuning = parsed.get("tuning_rules") or []
        if isinstance(tuning, list) and tuning:
            cleaned_t = [str(r).strip() for r in tuning if str(r).strip()][:4]
            if cleaned_t:
                parts.append("作者微调：" + "；".join(cleaned_t))
        profile = parsed.get("style_profile") or {}
        if isinstance(profile, dict) and str(profile.get("recipe") or "").strip():
            parts.append(_strip_quota_lines(str(profile["recipe"]))[:800])
        cal = parsed.get("calibration")
        if isinstance(cal, dict):
            anchor = calibration_anchor_text(cal)
            if anchor:
                parts.append(anchor)
        sample = str(parsed.get("sample_excerpt") or "").strip()
        if sample:
            parts.append(
                f"声线参考（只学口吻与节奏，不抄情节）：\n{_normalize_sample_quotes(sample[:600])}"
            )
        else:
            # 未贴自定义样章时，优先按当前场景注入声音家族范例库（18 段真人/精校）；
            # 若题材过滤为空，则退回声音家族自带的 sample_excerpt，避免预设包只剩空洞形容词。
            pack_id = str(parsed.get("style_pack_id") or "").strip()
            try:
                from app.services.style_examples import render_example_block
                from app.services.style_families import family_for_pack
                from app.services.writing_packs import find_style_by_label

                if not pack_id and tone:
                    hit_pack = find_style_by_label(tone)
                    pack_id = str((hit_pack or {}).get("id") or "").strip()
                family = family_for_pack(pack_id) if pack_id else None
                if family:
                    ex_block = render_example_block(
                        str(family.get("id") or ""),
                        scene_hint=scene_hint,
                        genre=genre or str(story.genre or ""),
                        limit=750,
                    )
                    if ex_block:
                        parts.append(
                            "声线参考（只学句法节奏与对话方式，不照抄人物、场景与情节）：\n"
                            + _normalize_sample_quotes(ex_block)
                        )
                    elif str(family.get("sample_excerpt") or "").strip():
                        parts.append(
                            "声线参考（只学句法节奏与对话方式，不照抄人物与雨夜敲门等情节）：\n"
                            + _normalize_sample_quotes(str(family["sample_excerpt"]).strip()[:600])
                        )
            except Exception as exc:  # noqa: BLE001
                logger.debug("声音家族范例注入跳过 story=%s: %s", getattr(story, "id", "-"), exc)
    raw = "\n".join(p for p in parts if p.strip())
    return _strip_quota_lines(raw)[:2800]


def _genre_voice_hint(
    genre: str,
    *,
    preserves_figurative: bool = False,
) -> str:
    """按题材松绑表达倾向；文学/古言声线豁免「强制大白话去比喻」约束。"""
    if preserves_figurative:
        return "保留本书选定的文学/古典意象与克制留白，注重器物、光线、停顿与潜台词；拒绝陈腐套话（空气凝固、眼神一冷等）。"
    g = (genre or "").strip()
    if not g:
        return ""
    if any(k in g for k in ("悬疑", "推理", "惊悚", "诡异", "规则", "刑侦", "恐怖")):
        return "冷冽克制、动作先于解释；少堆砌“像……”抒情比喻，避免连续用“掌心/指尖发烫 + 关灯独处”同一模板收尾。"
    if any(k in g for k in ("都市", "喜剧", "轻喜", "沙雕", "穿书", "日常", "甜宠", "言情", "爽", "系统", "职场", "娱乐")):
        return "保留接地气的活人感与推进速度：多让人物在来回对话、试探与利益拉扯里推进情节，少用大段阴沉心理独白拖慢节奏；动作干脆，允许简短内心吐槽、自然口语毛边与群演反应，避免滑进闷冷的悬疑独处腔。"
    if any(k in g for k in ("奇幻", "玄幻", "仙侠", "修仙", "武侠", "历史", "科幻", "古言", "架空")):
        return "用直白动作和口语对话讲清规则与冲突：少用“像……/如同……/……般”装饰比喻，不要写成慢吞吞的散文诗；每章用具体得失和选择推动局面。"
    return ""


def _parse_profile_characters(raw: str | None) -> list[dict[str, Any]]:
    """从 Story.character_profiles JSON 中提取结构化角色列表（自由文本时安静返回空列表）。"""
    import json

    text = (raw or "").strip()
    if not text or text[0] not in "{[":
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return []
    if isinstance(parsed, dict):
        items = parsed.get("characters")
    elif isinstance(parsed, list):
        items = parsed
    else:
        return []
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name:
            out.append(item)
    return out


def _character_anchors(
    bp: dict,
    bible: dict,
    profile_chars: list[dict[str, Any]] | None = None,
    *, scene: str | None = None,
) -> str:
    """当前人物动机与低频声线参考，不把蓝图的全书终局状态当作历史事实。"""
    hero = bible.get("protagonist")
    hero = hero if isinstance(hero, dict) else {}
    contracts = (bible.get("creation_contract") or {}).get("characters") or []
    people: dict[str, dict] = {}
    for group in ([hero], bible.get("supporting_cast") or [], contracts, bp.get("characters_state") or [], profile_chars or []):
        for raw in group:
            if not isinstance(raw, dict) or not (name := str(raw.get("name") or "").strip()):
                continue
            person = people.setdefault(name, {})
            profile = raw.get("profile")
            if isinstance(profile, dict):
                person.update({k: v for k, v in profile.items() if v})
            person.update({k: v for k, v in raw.items() if v})
            if "innerConflict" in raw or "painPoint" in raw:
                for key, alias in (("innerConflict", "inner_conflict"), ("painPoint", "pain_point")):
                    if key in raw:
                        person[alias] = raw[key]
    rows = []
    for name, c in people.items():
        main = name == hero.get("name") or c.get("role_type") == "protagonist" or c.get("roleType") == "main"
        if scene is not None and name != hero.get("name") and name not in scene:
            continue
        if scene is not None:
            c.pop("state", None)
            c.pop("current_state", None)
        role = str(c.get("role") or c.get("roleType") or c.get("role_type") or "")
        role = {"main": "主要角色", "secondary": "次要角色", "protagonist": "主角"}.get(role, role)
        gender = str(c.get("gender") or "").strip()
        meta = "，".join(x for x in (role, gender if gender in ("男", "女") else "") if x)
        state = str(c.get("state") or c.get("current_state") or c.get("starting_state") or c.get("personality") or "")
        line = "- " + name + (f"（{meta}）" if meta else "") + (f"：{state[:100]}" if state else "")
        traits = [("desire", "想要"), ("inner_conflict", "矛盾"), ("pain_point", "底线")]
        if main:
            traits.extend([("fear", "害怕"), ("drive", "驱动"), ("personality", "性格")])
        c.setdefault("desire", c.get("motivation"))
        cues = [f"{label}·{str(c[k])[:70]}" for k, label in traits if c.get(k) and c[k] != state]
        if cues:
            line += "；" + "；".join(cues)
        habit = c.get("speechHabit") or c.get("speech_habit") or c.get("speech") or c.get("voice")
        sample = c.get("voiceSample") or c.get("voice_sample") or c.get("catchphrase")
        voice = [f"{label}：{str(value)[:80]}" for label, value in (
            ("说话习惯", habit), ("典型台词", sample), ("动作", c.get("mannerism") if main else "")
        ) if value]
        if voice:
            line += "\n  低频参考，不必复现 · " + "；".join(voice)
        rows.append(line)
        if len(rows) == 10:
            break
    return "\n".join(rows)[:1500]


def load_v2_chapter_context(db: Session, story_id: int, chapter_number: int) -> dict[str, Any]:
    """加载 v2 流水线所需的干净上下文（含厚蓝图卡、前文原文、后章防剧透预告）。"""
    if chapter_number < 1:
        raise BadRequest("章节号必须 ≥1")
    story = db.get(Story, story_id)
    if not story:
        raise BadRequest("作品不存在")

    chapter = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id, Chapter.chapter_number == chapter_number)
        .first()
    )
    bp = get_story_blueprint(db, story_id) or {}
    bible = get_story_bible(db, story_id) or {}
    if not isinstance(bible, dict):
        bible = {}
    length_type = bp.get("length_type") or story.length_type or "long"
    node, prev_node, upcoming_nodes = _find_blueprint_neighbors(bp, chapter_number, length_type)
    node_title, node_summary = _extract_outline_leaf(story, chapter_number)

    title = (chapter.title if chapter else "") or str(node.get("name") or "") or node_title or f"第{chapter_number}章"
    summary = str(node.get("story") or "").strip() or str(node.get("summary") or "").strip() or node_summary
    card = extract_chapter_card(node)
    card_text = format_chapter_card_for_prompt(node)

    prev_text = ""
    blocked_draft = None
    prev_raw = ""
    prev_html = ""
    prev_chapter_id: int | None = None
    prev_texts: list[str] = []
    earlier_chapters: list[tuple[int, str]] = []
    if chapter_number > 1:
        recent_rows = (
            db.query(Chapter)
            .filter(
                Chapter.story_id == story_id,
                (Chapter.chapter_number >= max(1, chapter_number - 3)) | (Chapter.chapter_number == 1),
                Chapter.chapter_number < chapter_number,
                Chapter.novel_content.isnot(None),
            )
            .order_by(Chapter.chapter_number.asc())
            .all()
        )
        statuses = chapter_statuses(db, recent_rows)
        for row in recent_rows:
            if statuses[row.chapter_number] != "written":
                if statuses[row.chapter_number] == "draft" and row.chapter_number == chapter_number - 1:
                    blocked_draft = row.chapter_number
                continue
            plain = html_to_plain(row.novel_content)
            if plain.strip():
                prev_texts.append(plain)
                if row.chapter_number < chapter_number - 1:
                    earlier_chapters.append((row.chapter_number, plain))
            if row.chapter_number == chapter_number - 1:
                prev_chapter_id = row.id
                prev_html = row.novel_content
                prev_raw = plain
                prev_text = prev_raw if len(prev_raw) <= 6000 else prev_raw[:2500] + "\n……（中段略）……\n" + prev_raw[-3500:]
    # 作者资料独立通道（#1323/#1330）：避免长篇历史挤掉 CraftDoc 核心设定
    from app.services.blueprint_state_guard import load_author_craft_excerpt

    author_docs = load_author_craft_excerpt(db, story_id)
    profile_chars = _parse_profile_characters(getattr(story, "character_profiles", None))
    from app.services.style_constraint_schema import parse_constraint
    from app.services.style_families import resolve_voice_vector
    from app.services.writing_packs import find_style_by_label, preserves_figurative_voice

    parsed_sc = parse_constraint(story.style_constraint) or {}
    sc_pack_id = str(parsed_sc.get("style_pack_id") or "").strip()
    if not sc_pack_id and parsed_sc.get("tone"):
        hit_pack = find_style_by_label(str(parsed_sc.get("tone")))
        sc_pack_id = str((hit_pack or {}).get("id") or "").strip()
    preserves_fig = preserves_figurative_voice(parsed_sc, style_pack_id=sc_pack_id)
    style_cal = parsed_sc.get("calibration") if isinstance(parsed_sc.get("calibration"), dict) else None
    avoid_terms = [str(x).strip() for x in ((style_cal or {}).get("avoid_terms") or []) if str(x).strip()]
    sc_profile = parsed_sc.get("style_profile") if isinstance(parsed_sc.get("style_profile"), dict) else {}
    style_baseline = style_cal or (sc_profile.get("fingerprint") if isinstance(sc_profile.get("fingerprint"), dict) else None)
    voice_family_vector = (
        resolve_voice_vector(sc_pack_id, parsed_sc.get("params"), parsed_sc.get("voice_vector"))
        if sc_pack_id else {}
    )
    style_note = _build_style_expression_note(
        db, story, scene_hint=f"{title}\n{summary}", genre=story.genre or "",
    )
    style_reference = ""
    if "声线参考" not in style_note and chapter_number > 1:
        try:
            from app.services.conversation_tools.writing._context import _load_style_reference

            ref = _load_style_reference(db, story_id, chapter_number).strip()
            # 若选中的样章就是当前已完整传入的上一章开头/片段，不再重复塞入浪费上下文
            if ref and (not prev_text or ref[:120] not in prev_text):
                style_reference = ref[:650]
        except Exception as exc:  # noqa: BLE001 文风参考优雅降级
            logger.debug("v2 样章声线参考跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    nodes = [n for act in bp.get("acts") or [] for n in _contract_chapters(act, length_type)
             if isinstance(n, dict) and n.get("number")]
    notes = planning_notes(bp, nodes, chapter_number, prev_texts)
    hero = bible.get("protagonist")
    if isinstance(hero, dict) and hero.get("arc"):
        # 规划可以参考弧线起点；明确写出的终局不经细纲中转到正文。
        start = re.split(r"→|->|最终|，到", str(hero["arc"]), maxsplit=1)[0]
        notes.append("人物弧线起点（结合前文判断当前变化）：" + start[:100])
    upcoming_lines: list[str] = []
    for up in upcoming_nodes:
        up_num = up.get("number")
        up_name = str(up.get("name") or f"第{up_num}章").strip()
        up_hint = str(up.get("purpose") or up.get("summary") or up.get("story") or "").strip()
        if up_hint:
            upcoming_lines.append(f"- 第{up_num}章《{up_name}》：{up_hint[:140]}")
        else:
            upcoming_lines.append(f"- 第{up_num}章《{up_name}》")
    upcoming_preview = "\n".join(upcoming_lines)

    raw_rules = bp.get("rules") if isinstance(bp.get("rules"), list) and bp.get("rules") else bible.get("world_rules")
    rules_list = [str(r).strip() for r in (raw_rules or []) if str(r).strip()][:8]
    target_words = get_bible_word_count(db, story_id) or int((bp.get("spec") or {}).get("target_words") or 0) or 2200

    from app.services.writing_skills import VALID_STAGES, render_skills_for_stage

    stage_skills = {
        stage: render_skills_for_stage(story, stage)
        for stage in VALID_STAGES
    }

    pov_name = str(card.get("pov_character") or "").strip()
    epistemic_lines: list[str] = []
    if pov_name:
        epistemic_lines.append(f"主视角角色：{pov_name}（读者已知 ≠ 角色已知，未在本视角内亲眼看到/听到/推断出的信息不得当成角色已知）。")
    if upcoming_preview:
        epistemic_lines.append("后续章预告与未揭示线索仅属规划/读者层，当前章节角色绝不可提前知情或说破。")
    avoid_list = card.get("must_avoid") or []
    if avoid_list:
        epistemic_lines.append("本章禁泄/避让：" + "；".join(str(x).strip() for x in avoid_list[:4] if str(x).strip()))

    protagonist_name = ""
    p_info = bible.get("protagonist") if isinstance(bible.get("protagonist"), dict) else {}
    if p_info and p_info.get("name"):
        protagonist_name = str(p_info["name"]).strip()[:40]
    if not protagonist_name:
        protagonist_name = pov_name

    canon_names: list[str] = []
    for src in (bp.get("characters_state") or [], bible.get("supporting_cast") or [], profile_chars):
        for c in src:
            if isinstance(c, dict):
                nm = str(c.get("name") or "").strip()
                if nm and nm not in canon_names:
                    canon_names.append(nm)

    if protagonist_name and protagonist_name not in canon_names:
        canon_names.insert(0, protagonist_name)
    freshness_memo = build_prewrite_freshness_memo(prev_texts, chapter_number, names=canon_names)
    return {
        "planning_notes": notes,
        "author_docs": author_docs if chapter_number > 1 else load_author_craft_excerpt(db, story_id),
        "future_locations": future_locations(upcoming_nodes, summary),
        "core_experience": str((bp.get("spec") or {}).get("core_experience") or "")[:150],
        "story_id": story_id,
        "chapter_id": chapter.id if chapter else None,
        "chapter_number": chapter_number,
        "content_version": chapter.content_version if chapter else 0,
        "title": title,
        "genre": story.genre or "",
        "perspective": story.perspective or "",
        "protagonist_name": protagonist_name,
        "premise": str(bp.get("premise") or story.description or "")[:600],
        "summary": summary[:1200],
        "card": card,
        "card_text": card_text,
        "prev_node_summary": str((prev_node or {}).get("summary") or (prev_node or {}).get("story") or "")[:300],
        "prev_chapter_id": prev_chapter_id,
        "blocked_draft": blocked_draft,
        "prev_html": prev_html,
        "prev_text": prev_text,
        "prev_texts": prev_texts,
        "earlier_chapters": earlier_chapters,
        "length_type": length_type,
        "prev_chapter_sha256": compute_prose_sha256(prev_raw) if prev_raw else "",
        "freshness_memo": freshness_memo,
        "genre_voice_hint": _genre_voice_hint(story.genre or "", preserves_figurative=preserves_fig),
        "preserves_figurative": preserves_fig,
        "style_calibration": style_cal,
        "style_baseline": style_baseline,
        "avoid_terms": avoid_terms,
        "voice_family_vector": voice_family_vector,
        "upcoming_preview": upcoming_preview,
        "epistemic_guard": "\n".join(f"- {ln}" for ln in epistemic_lines)[:700],
        "characters_text": _character_anchors(
            bp, bible, profile_chars,
            scene="\n".join([protagonist_name, title, summary, prev_text[-900:], *card["key_events"]]),
        ),
        "world_rules": "\n".join(f"- {r[:160]}" for r in rules_list),
        "style_note": style_note,
        "style_reference": style_reference,
        "stage_skills": stage_skills,
        "target_words": target_words,
        "canon_names": canon_names,
        "existing_body": html_to_plain(chapter.novel_content or "") if chapter and chapter.novel_content else "",
        # 异步长程记忆槽（sync 调用为空串，async 调用自动填充且严格切片到 chapter_number - 1）
        "memory_author_settings": "",
        "memory_prev_setting": "",
        "memory_prev_setting_has_time": False,
        "memory_prev_affect": "",
        "memory_item_anchor": "",
        "memory_spatial_anchor": "",
        "memory_foreshadow_plan": "",
        "foreshadow_seeds": _current_seeds(bible, chapter_number),
        "memory_core_anchor": "",
        "memory_graph_anchor": "",
        "memory_recall_text": "",
        "memory_pending_fs": "",
    }


def _extract_foreshadow_chapter_num(item: dict[str, Any]) -> int | None:
    for key in ("planted_chapter", "first_chapter", "chapter_number", "chapter"):
        val = item.get(key)
        if val is None and isinstance(item.get("attributes"), dict):
            val = item["attributes"].get(key)
        try:
            if val is not None and int(val) > 0:
                return int(val)
        except (TypeError, ValueError):
            continue
    return None


async def load_v2_chapter_context_async(
    db: Session,
    story_id: int,
    chapter_number: int,
) -> dict[str, Any]:
    """异步加载 v2 上下文：在厚蓝图卡/前文基础上接入严格按章切片的长程记忆。

    所有记忆与召回源均优雅降级（SQLite、图谱离线或超时绝不阻塞写作），
    并严格过滤为 chapter < target_chapter，防止后续章剧透倒灌。
    """
    ctx = load_v2_chapter_context(db, story_id, chapter_number)
    source = "\n".join(p for p in (ctx["summary"], _writing_context(ctx)["card_text"], ctx["prev_text"][-1200:]) if p).strip()
    protagonist_name = str(ctx.get("protagonist_name") or "").strip()

    world: dict = {}
    # 0. 作者永久固定设定（MemoryCorrectionEditor scope='story'，全章最高优先级）
    try:
        from app.services import memory_facts

        world = await memory_facts.get_story_world_state(
            story_id,
            chapter_end=max(0, chapter_number - 1),
            include_planned_foreshadowing=False,
            verified_only=True,
        )
        as_lines: list[str] = []
        for ch_item in (world.get("characters") or []):
            if not isinstance(ch_item, dict):
                continue
            settings = [str(s).strip() for s in (ch_item.get("author_settings") or []) if str(s).strip()]
            nm = str(ch_item.get("name") or "").strip()
            if nm and settings:
                as_lines.append(f"- {nm}：{'；'.join(settings[:4])}")
            if len(as_lines) >= 8:
                break
        if as_lines:
            ctx["memory_author_settings"] = "\n".join(as_lines)[:650]
    except Exception as exc:  # noqa: BLE001 降级不阻塞写作
        logger.debug("v2 作者固定设定跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    # 1. 圣经伏笔计划（标注为 [计划]，严格区别于已发生事实）
    try:
        from app.services.conversation_tools.anchors import _build_bible_anchor

        _, bible_anchor = await _build_bible_anchor(story_id, chapter_number)
        if bible_anchor:
            ctx["memory_foreshadow_plan"] = bible_anchor
    except Exception as exc:  # noqa: BLE001 降级不阻塞写作
        logger.debug("v2 圣经伏笔锚点跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    if chapter_number <= 1:
        return ctx

    # 1.5 上章核验场景（时间/地点/环境）与上章人物情绪态度（源指纹严格校验）
    prev_html = str(ctx.get("prev_html") or "")
    prev_chapter_id = ctx.get("prev_chapter_id")
    if prev_html:
        try:
            from app.services import memory_facts
            from app.services.writing_context import chapter_scene_settings, chapter_setting

            prev_fact = await memory_facts.get_chapter_memory_fact(story_id, chapter_number - 1)
            if prev_fact is not None:
                setting = chapter_setting(prev_html, prev_fact)
                scenes = chapter_scene_settings(prev_html, prev_fact)
                s_parts: list[str] = []
                if setting.get("time"):
                    s_parts.append(f"时间：{setting['time']}")
                    ctx["memory_prev_setting_has_time"] = True
                if setting.get("location"):
                    s_parts.append(f"地点：{setting['location']}")
                if setting.get("environment"):
                    s_parts.append(f"环境：{setting['environment'][:60]}")
                if s_parts:
                    extra_scene = ""
                    if len(scenes) >= 2:
                        prior_loc = str(scenes[-2].get("location") or "").strip()
                        if prior_loc and prior_loc != setting.get("location"):
                            extra_scene = f"（前段场景：{prior_loc}）"
                    ctx["memory_prev_setting"] = (" / ".join(s_parts) + extra_scene)[:220]

                obs = await memory_facts.get_chapter_observation_entries(
                    story_id,
                    chapter_number - 1,
                    fact=prev_fact,
                    content=prev_html,
                    chapter_id=prev_chapter_id,
                )
                aff_lines: list[str] = []
                for nm, entry in (obs or {}).items():
                    if not isinstance(entry, dict):
                        continue
                    emos = [
                        str(e.get("label") or "").strip()
                        for e in (entry.get("emotions") or [])
                        if isinstance(e, dict) and str(e.get("label") or "").strip()
                    ][:3]
                    atts = [
                        f"对{str(a.get('target') or '').strip()}={str(a.get('label') or '').strip()}"
                        for a in (entry.get("attitudes") or [])
                        if isinstance(a, dict) and str(a.get("target") or "").strip() and str(a.get("label") or "").strip()
                    ][:3]
                    notes = [
                        str(n).strip()
                        for n in (entry.get("author_observation_notes") or [])
                        if str(n).strip()
                    ][:2]
                    segs: list[str] = []
                    if emos:
                        segs.append("情绪：" + "、".join(emos))
                    if atts:
                        segs.append("态度：" + "、".join(atts))
                    if notes:
                        segs.append("作者备注：" + "；".join(notes))
                    if segs:
                        aff_lines.append(f"- {nm}（{'；'.join(segs)}）")
                    if len(aff_lines) >= 6:
                        break
                if aff_lines:
                    ctx["memory_prev_affect"] = "\n".join(aff_lines)[:500]
        except Exception as exc:  # noqa: BLE001 降级不阻塞写作
            logger.debug("v2 上章核验场景/情绪跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    # 2. 长程道具归属轨迹与不可逆毁损/封禁设施（Ch1 ~ N-1）
    try:
        from app.services.conversation_tools.writing._context import _prewrite_item_anchor

        item_anchor = await _prewrite_item_anchor(story_id, chapter_number, source)
        if item_anchor:
            ctx["memory_item_anchor"] = item_anchor[:950]
    except Exception as exc:  # noqa: BLE001 降级不阻塞写作
        logger.debug("v2 道具轨迹锚点跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    # 2.5 复用已有 WorldStructure 的父子包含与空间连通边（零新表；仅保留涉及本章/上章地点的 ≤5 条）
    try:
        from src.db import world_structure_store

        ws = await world_structure_store.load(str(story_id))
        if ws is not None:
            focus = f"{source}\n{ctx.get('memory_prev_setting', '')}\n{ctx.get('prev_text', '')[-600:]}"
            spatial_text = _spatial_anchor_from_ws(ws, focus, chapter_number=chapter_number)
            if spatial_text:
                ctx["memory_spatial_anchor"] = spatial_text
    except Exception as exc:  # noqa: BLE001 降级不阻塞写作
        logger.debug("v2 空间关系锚点跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    # 3. 历史图谱锚点（chapter_end = chapter_number - 1，防未来状态污染）
    try:
        from app.services.conversation_tools.anchors import _build_writing_anchors

        core_anchor, graph_anchor = await _build_writing_anchors(
            story_id,
            ctx["summary"],
            ctx["prev_text"][-1500:],
            protagonist_name,
            chapter_number,
            include_plan=False,
        )
        if core_anchor:
            ctx["memory_core_anchor"] = core_anchor[:700]
        if graph_anchor:
            ctx["memory_graph_anchor"] = graph_anchor[:1200]
    except Exception as exc:  # noqa: BLE001 降级不阻塞写作
        logger.debug("v2 图谱锚点跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    # 4. 已埋待回收伏笔（要求有明确来源章号且早于当前章）
    try:
        from app.services import memory_facts

        fs_items = world.get("foreshadowing", [])
        lines: list[str] = []
        for item in (fs_items or []):
            if not isinstance(item, dict) or (item.get("latest_status") or item.get("status") or "pending") != "pending":
                continue
            planted_ch = _extract_foreshadow_chapter_num(item)
            if not planted_ch or planted_ch >= chapter_number:
                continue
            name = str(item.get("name") or item.get("summary") or "").strip()
            summary = str(item.get("summary") or "").strip()
            if not name:
                continue
            tag = f"第{planted_ch}章已埋" if planted_ch else "已埋"
            desc = f"：{summary[:80]}" if summary and summary != name else ""
            lines.append(f"- [{tag}·待回收] 「{name[:40]}」{desc}")
            if len(lines) >= 6:
                break
        if lines:
            ctx["memory_pending_fs"] = "\n".join(lines)[:700]
    except Exception as exc:  # noqa: BLE001 降级不阻塞写作
        logger.debug("v2 待回收伏笔读取跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    # 5. 相关上下文轻量召回（超时 2s 自动降级）
    if len(source) >= 8:
        try:
            from app.services.recall_service import recall_for_context

            recalled = await recall_for_context(story_id, source[:1200], chapter_end=chapter_number - 1)
            rec_lines: list[str] = []
            already = f"{ctx['memory_core_anchor']}\n{ctx['memory_graph_anchor']}\n{ctx['memory_pending_fs']}"
            for ent in recalled.get("characters") or []:
                nm = str(ent.get("name") or "").strip()
                sm = str(ent.get("summary") or "").strip()
                if nm and nm not in already:
                    rec_lines.append(f"- 相关实体「{nm}」：{sm[:80]}")
            for fact in recalled.get("related_facts") or []:
                ft = str(fact.get("fact") or "").strip()
                if ft and ft[:20] not in already:
                    rec_lines.append(f"- 历史事实：{ft[:120]}")
            if rec_lines:
                ctx["memory_recall_text"] = "\n".join(rec_lines[:5])[:650]
        except Exception as exc:  # noqa: BLE001 降级不阻塞写作
            logger.debug("v2 上下文召回跳过 story=%s ch=%s: %s", story_id, chapter_number, exc)

    return ctx


def _current_seeds(bible: dict, number: int) -> str:
    """直接投影可见字段，不能先拼出带答案的字符串再截断。"""
    lines = []
    for item in bible.get("foreshadowing_plan") or []:
        if not isinstance(item, dict) or not item.get("seed"):
            continue
        seed = " ".join(str(item["seed"]).split())[:100]
        if str(item.get("payoff_chapter")) == str(number):
            lines.append(f"- 本章要回收的伏笔：「{seed}」→ {str(item.get('payoff') or '')[:120]}")
        elif str(item.get("setup_chapter")) == str(number):
            lines.append(f"- 本章要埋的伏笔：「{seed}」（本章只埋不破）")
    return "\n".join(lines)[:700]


def _strip_foreshadow_payoffs(text: str) -> str:
    """旧版锚点按行截去整个回收尾注，嵌套括号、截断或换行均不能放出答案。"""
    lines = []
    for line in (text or "").splitlines():
        if "本章要回收的伏笔" in line:
            lines.append(line)
        elif "本章要埋的伏笔" in line:
            seed = re.split(r"[（(]后续", line, maxsplit=1)[0]
            lines.append(seed + "（本章只埋不破）")
    return "\n".join(lines)


def _writing_context(ctx: dict) -> dict:
    """规划输出会流入正文。两者都只取当前章卡，审稿保留完整避让项和未来规划。"""
    card = dict(ctx.get("card") or {})
    if card.get("must_avoid"):
        card["must_avoid"] = ["本章只推进已列事件，线索可出现，不解释其最终含义。"]
    guard = "\n".join(line for line in str(ctx.get("epistemic_guard") or "").splitlines()
                      if "本章禁泄/避让" not in line and "后续章预告" not in line)
    seeds = ctx.get("foreshadow_seeds")
    if seeds is None:
        seeds = _strip_foreshadow_payoffs(ctx.get("memory_foreshadow_plan", ""))
    return {**ctx, "card": card, "card_text": format_chapter_card_for_prompt(card),
            "memory_foreshadow_plan": seeds,
            "epistemic_guard": guard, "upcoming_preview": ""}


def _spatial_anchor_from_ws(ws: Any, focus_text: str, *, chapter_number: int | None = None) -> str:
    """从已有 WorldStructure 提取与当前场景相关的父子包含和空间连通边（≤5 条，严格按前章证据过滤）。"""
    focus = str(focus_text or "")
    if not focus:
        return ""
    lines: list[str] = []
    for child, parent in (getattr(ws, "location_parents", None) or {}).items():
        c, p = str(child or "").strip(), str(parent or "").strip()
        if c and p and (c in focus or p in focus):
            line = f"- {c} 位于 {p} 内"
            if line not in lines:
                lines.append(line)
        if len(lines) >= 5:
            break
    if len(lines) < 5:
        for rel in getattr(ws, "completed_spatial_relations", None) or []:
            if not isinstance(rel, dict):
                continue
            if chapter_number is not None:
                raw_ev = rel.get("evidence_chapters")
                ev_nums: list[int] = []
                if isinstance(raw_ev, (list, tuple, set)):
                    for ch in raw_ev:
                        try:
                            ev_nums.append(int(ch))
                        except (TypeError, ValueError):
                            continue
                if not any(ch < chapter_number for ch in ev_nums):
                    continue
            src = str(rel.get("source") or "").strip()
            dst = str(rel.get("target") or "").strip()
            val = str(rel.get("value") or rel.get("relation_type") or "").strip()
            if src and dst and val and (src in focus or dst in focus):
                line = f"- {src} ↔ {dst}：{val}"
                if line not in lines:
                    lines.append(line)
            if len(lines) >= 5:
                break
    return "\n".join(lines)[:320]


def _format_long_range_memory_blocks(ctx: dict[str, Any]) -> list[str]:
    """按优先级输出严格边界的长程记忆块（零空块，避免稀释注意）。"""
    blocks: list[str] = []
    if ctx.get("memory_author_settings"):
        blocks.append(f"【作者固定设定（最高优先级，覆盖自动提取与模型推断）】\n{ctx['memory_author_settings']}")
    if ctx.get("memory_prev_affect"):
        blocks.append(f"【上章核验情绪与态度（仅上章观察，允许本章自然演进，非永久人设）】\n{ctx['memory_prev_affect']}")
    if ctx.get("memory_item_anchor"):
        blocks.append(f"【道具与设施硬约束（截至第{max(0, ctx['chapter_number'] - 1)}章）】\n{ctx['memory_item_anchor']}")
    if ctx.get("memory_spatial_anchor"):
        blocks.append(f"【空间包含与连通约束（已抽取）】\n{ctx['memory_spatial_anchor']}")
    if ctx.get("memory_pending_fs"):
        blocks.append(f"【已发生·待回收伏笔（FS_CANDIDATE，回收须有原文证据落地）】\n{ctx['memory_pending_fs']}")
    if ctx.get("memory_foreshadow_plan"):
        plan_text = str(ctx["memory_foreshadow_plan"])
        blocks.append(f"【伏笔规划（标注为[计划]，非已发生事实）】\n{plan_text}")
    if ctx.get("memory_core_anchor"):
        blocks.append(f"【核心未解冲突与活跃线】\n{ctx['memory_core_anchor']}")
    if ctx.get("memory_graph_anchor"):
        blocks.append(f"【历史人物/事件锚点（截至第{max(0, ctx['chapter_number'] - 1)}章）】\n{ctx['memory_graph_anchor']}")
    if ctx.get("memory_recall_text"):
        blocks.append(f"【相关历史召回】\n{ctx['memory_recall_text']}")
    return blocks


def _trim_outline_text(raw: str, limit: int = 320) -> str:
    text = " ".join(str(raw or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    last_end = max(cut.rfind(p) for p in ("。", "！", "？", "；"))
    if last_end >= limit // 2:
        return cut[: last_end + 1]
    return cut


def normalize_short_outline(items: object) -> list[dict[str, str]]:
    """清洗短细纲列表：最多 6 条，tag 归一到合法集合，超长按句末截断。"""
    if not isinstance(items, (list, tuple)):
        return []
    out: list[dict[str, str]] = []
    for idx, raw in enumerate(items):
        if not isinstance(raw, dict):
            continue
        text = _trim_outline_text(raw.get("text") or "", 320)
        if not text:
            continue
        tag = str(raw.get("tag") or "行动转折").strip()
        if tag not in SHORT_OUTLINE_TAGS:
            tag = "行动转折"
        item_id = str(raw.get("id") or f"so-{idx + 1}-{uuid.uuid4().hex[:6]}")
        out.append({"id": item_id, "tag": tag, "text": text})
        if len(out) >= 6:
            break
    return out


def format_short_outline(items: list[dict[str, str]] | None) -> str:
    normalized = normalize_short_outline(items or [])
    if not normalized:
        return ""
    return "\n".join(f"- [{it['tag']}] {it['text']}" for it in normalized)


def _assemble_planning_payload(ctx: dict[str, Any], guidance: str = "") -> str:
    ctx = _writing_context(ctx)
    blocks: list[str] = [f"【本章】第{ctx['chapter_number']}章《{ctx['title']}》"]
    if ctx["summary"]:
        blocks.append(f"【章纲/本章故事】\n{ctx['summary']}")
    if ctx["card_text"]:
        blocks.append(f"【章节设计卡】\n{ctx['card_text']}")
    if ctx["characters_text"]:
        blocks.append(f"【主要人物与状态】\n{ctx['characters_text']}")
    if ctx["world_rules"]:
        blocks.append(f"【世界规则】\n{ctx['world_rules']}")
    if ctx.get("epistemic_guard"):
        blocks.append(f"【视角与知情边界（读者已知 ≠ 角色已知）】\n{ctx['epistemic_guard']}")
    blocks.extend(_format_long_range_memory_blocks(ctx))
    if ctx["prev_text"]:
        blocks.append(f"【上一章已保存正文（片段）】\n{ctx['prev_text'][-3200:]}")
    elif ctx["prev_node_summary"]:
        blocks.append(f"【上一章概要】\n{ctx['prev_node_summary']}")
    if ctx.get("core_experience"):
        blocks.append("【核心看点】" + ctx["core_experience"])
    blocks.extend(ctx.get("planning_notes") or [])
    planning_skill = str((ctx.get("stage_skills") or {}).get("planning") or "").strip()
    if planning_skill:
        blocks.append(f"【规划阶段写作技能】\n{planning_skill}")
    if guidance.strip():
        blocks.append(f"【作者本次补充要求】\n{guidance.strip()[:600]}")
    return "\n\n".join(blocks)


def extract_landed_facts(
    prev_text: str,
    canon_names: list[str] | None = None,
    *,
    world_rules: str = "",
) -> str:
    """零 LLM 从上一章正文提取「已落地事实卡」：时段 / 已听见关键原话 / 已读线索 / 物件去向。

    专门解决「上一章刚说出“姐妹”或“底片留给他”，下一章却退回章纲假装没听见、重翻一遍纸袋」的断链。
    """
    raw = (prev_text or "").strip()
    if not raw:
        return ""

    lines: list[str] = []
    # 1. 上章真实时段（防“夜里十一点”→“白天来取”）
    t_cues: list[str] = []
    for m in _TIME_CUE_RE.findall(raw):
        if m not in t_cues:
            t_cues.append(m)
        if len(t_cues) >= 5:
            break
    if t_cues:
        lines.append(f"上章出现时段：{' / '.join(t_cues)}（提及上章会面时须严格对表，勿把夜里写成“白天”）")

    # 2. 主角亲耳听见的关键揭示/对白（保留紧随句末标点的收尾引号，过滤孤立引号碎片）
    sents = [
        p.strip()
        for p in re.split(r"(?<=[。！？])[”’]?|\n+", raw)
        if p.strip() and len(re.sub(r"[\s“”\"'。！？；，、：:]", "", p)) >= 2
    ]
    reveal_re = re.compile(
        r"姐妹|双胞|双胎|兄弟|亲生|送养|托付|协议|答应|秘密|真相|其实|原本|原来|瞒着|骗|假账|欠条|赔|偷|杀|死了|女儿|儿子"
    )
    heard: list[str] = []
    for idx, s in enumerate(sents):
        if ("“" in s or "”" in s) and reveal_re.search(s):
            snippet = " ".join(s.split())[:110]
            if snippet not in heard:
                heard.append(snippet)
            if idx + 1 < len(sents):
                nxt = " ".join(sents[idx + 1].split())
                if ("“" in nxt or "”" in nxt) and 2 <= len(re.sub(r"[\s“”\"'。！？；，]", "", nxt)) <= 40 and nxt not in heard:
                    heard.append(nxt)
        if len(heard) >= 4:
            break
    if heard:
        lines.append("上章已当面说出口的关键原话（本章角色已经听见，必须回应或承接，严禁假装没听见）：")
        for h in heard:
            lines.append(f"  · {h}")

    # 3. 已经读完/看清的线索与字条
    clue_re = re.compile(r"字迹|写着|收据|手记|协议|看清|认出|一模一样|铅笔字|布鞋|印记|水印|番号|编号")
    clues: list[str] = []
    for s in sents:
        if clue_re.search(s) and ("“" in s or "：" in s or "是" in s) and len(s) >= 12:
            snippet = " ".join(s.split())[:90]
            if snippet not in clues and not any(snippet[:24] in h for h in heard):
                clues.append(snippet)
        if len(clues) >= 3:
            break
    if clues:
        lines.append("上章已读完/已看清的线索（勿再演一遍“翻开→认出→惊讶”）：")
        for c in clues:
            lines.append(f"  · {c}")

    # 4. 关键物件最后位置（复用 state_evidence + 末尾道具行）
    ev = state_evidence(raw, canon_names or [])
    if ev.get("items"):
        item_quotes = [str(it.get("quote") or "")[:72] for it in ev["items"][-3:] if it.get("quote")]
        if item_quotes:
            lines.append("上章物件最后动作：" + "；".join(item_quotes))

    # 5. 唯一编号与日期锚点（防 Ch2 乱改月份、Ch3 凭空再造第二份同编号原件）
    id_codes = list(
        dict.fromkeys(re.findall(r"(?<![A-Za-z0-9])[A-Z]{1,3}-\d{2,5}(?![A-Za-z0-9])", raw))
    )[:4]
    ym_dates = list(
        dict.fromkeys(
            re.findall(
                r"(?:19|20)\d{2}\.\d{2}|[一二三四五六七八九十〇零]{4}年[一二三四五六七八九十]{1,2}月",
                raw,
            )
        )
    )[:4]
    uniq_rule = bool(re.search(r"仅此一[卷份张本枚]|只有一[卷份张本枚]|唯一[^。！？\n]{0,6}[卷份张本枚]", world_rules or ""))
    if id_codes or ym_dates:
        anchors = " / ".join([*id_codes, *ym_dates])
        tail = "（唯一原件不得凭空再造第二份同编号；若写不同日期须交代关联，勿无意改写）" if uniq_rule or id_codes else "（若写不同日期须交代关联，勿无意改写）"
        lines.append(f"编号与日期锚点：{anchors}{tail}")
    return "\n".join(lines)[:920]


def detect_pending_reveal(prev_text: str, current_summary: str) -> str:
    """检测上章结尾是否刚当面抛出重大揭示，而本章旧章纲却偏重独自翻旧物/拖延。"""
    raw = (prev_text or "").strip()
    summary = (current_summary or "").strip()
    if not raw or not summary:
        return ""
    # 若本章章纲本身已安排正面回应/追问/对质，则无需强制覆盖。
    if re.search(r"追问|对质|逼问|质问|回应|追上|拦住|求证|摊牌|去找.{0,4}问", summary):
        return ""
    if not re.search(r"独自|回店|翻.{0,4}(?:影集|抽屉|遗物|旧物|资料|箱)|整理|查.{0,4}记录|回房|回屋|睡觉", summary):
        return ""
    tail = raw[-1600:]
    sents = [
        p.strip()
        for p in re.split(r"(?<=[。！？])[”’]?|\n+", tail)
        if p.strip() and len(re.sub(r"[\s“”\"'。！？；，、：:]", "", p)) >= 4
    ]
    shock_re = re.compile(
        r"姐妹|双胞|双胎|兄弟|亲生|送养|托付|协议|私生|其实我|假账|背叛|出轨|卧底|离婚|退婚|遗嘱|遗产"
    )
    shocks: list[str] = []
    for s in sents:
        if ("“" in s or "”" in s) and shock_re.search(s):
            q = " ".join(s.split())[:100]
            if q not in shocks:
                shocks.append(q)
        if len(shocks) >= 2:
            break
    if not shocks:
        return ""
    return (
        "上章末尾已当面说出震撼原话：" + " / ".join(f"「{q}」" for q in shocks) + "\n"
        "但本章预设章纲偏重独自翻查旧物或拖延，没有正面回应这句话。\n"
        "优先级修正：必须让主角在本章**先正面消化、追问或采取有后果的行动回应这句话**（优先安排当面追问/电话求证/拦人交锋，至少有 1 轮真实对白碰撞，不要整章沉默独处翻东西），再顺势带出本章预设的新线索。"
    )


def _scene_materials(ctx: dict, guidance: str) -> scene_draft.SceneMaterials:
    visible = _writing_context(ctx)
    ch_no = int(visible.get("chapter_number") or 1)
    prev_raw = str(visible.get("prev_text") or "")
    handoff = _build_transition_handoff(visible)
    landed = (
        extract_landed_facts(prev_raw, visible.get("canon_names"), world_rules=str(visible.get("world_rules") or ""))
        if ch_no > 1 else ""
    )
    reveal_override = detect_pending_reveal(prev_raw, str(visible.get("summary") or "")) if ch_no > 1 else ""
    return scene_draft.assemble(
        visible,
        _format_long_range_memory_blocks(visible),
        guidance,
        handoff=handoff,
        landed_facts=landed,
        reveal_override=reveal_override,
    )


def _scene_outline(items: object, previous: str) -> list[dict[str, str]]:
    # 旧细纲中的避让提示可能写明谜底。只有原文可定位的前情才可作为已发生事实。
    return [
        item for item in normalize_short_outline(items)
        if item["tag"] != "避让提示" and (item["tag"] != "前文完成" or item["text"] in previous)
    ]


async def generate_short_outline(
    ctx: dict[str, Any],
    cfg: TextModelConfig,
    *,
    guidance: str = "",
) -> list[dict[str, str]]:
    """生成 3~6 条可编辑写前短细纲（planning 阶段使用有上限思考策略）。"""
    if ctx.get("blocked_draft"):
        raise BadRequest(draft_notice(ctx["blocked_draft"]))
    material = _scene_materials(ctx, guidance) if scene_draft.enabled(ctx) else None
    return await _plan_outline(ctx, cfg, guidance, material)


async def _plan_outline(
    ctx: dict[str, Any],
    cfg: TextModelConfig,
    guidance: str,
    material: scene_draft.SceneMaterials | None,
) -> list[dict[str, str]]:
    if material:
        system, user_prompt = material.plan_request()
    else:
        system = _SHORT_OUTLINE_SYSTEM
        user_prompt = _assemble_planning_payload(ctx, guidance=guidance)
    for attempt in range(1, 3):
        req_user = user_prompt if attempt == 1 else (
            user_prompt
            + "\n\n【重试提醒】上一次输出缺少有效 JSON 或缺少「原目标 / 行动转折 / 结尾状态」标签。"
            "请严格只输出 {\"items\":[...]}，至少包含 1 条原目标、1 条行动转折、1 条结尾状态。"
        )
        try:
            raw = await _complete_with_bounded_thinking(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": req_user},
                ],
                cfg,
                timeout=90,
                max_tokens=3200,
                budget_tokens=1024,
            )
        except EmptyModelResponse as exc:
            if attempt == 2:
                raise UpstreamError("写前短细纲生成返回空内容，请重试") from exc
            continue
        try:
            parsed = parse_llm_json(raw, expect=dict)
        except LLMJSONParseError as exc:
            logger.warning("短细纲 JSON 解析失败 ch=%s attempt=%d: %s", ctx["chapter_number"], attempt, exc)
            if attempt == 2:
                raise UpstreamError("写前短细纲格式异常，请重试") from exc
            continue
        items = normalize_short_outline(parsed.get("items"))
        if material:
            items = _scene_outline(items, material.previous)
            if not any(item["tag"] in ("原目标", "行动转折", "结尾状态") for item in items):
                logger.warning("短细纲缺少核心标签 ch=%s attempt=%d items=%s", ctx["chapter_number"], attempt, items)
                if attempt == 2:
                    raise UpstreamError("细纲没有本章可写的内容，请重新生成或手动填写")
                continue
        if items:
            return items
    raise UpstreamError("写前短细纲未生成有效要点，请重试")


def _model_writing_notes(cfg: TextModelConfig | None) -> str:
    """读取当前模型端点专属的避坑经验卡（换模型自动切换，不污染其他模型）。"""
    caps = getattr(cfg, "capabilities", None)
    if not isinstance(caps, dict):
        return ""
    return " ".join(str(caps.get("writing_notes") or "").split())[:300]


_TIME_CUE_RE = re.compile(
    r"(?:凌晨|上午|中午|下午|傍晚|深夜|半夜|昨晚|昨夜|次日|第二天|第三天|隔天|三天前|两天前|一周前|去年[一二三四五六七八九十0-9]+月|[一二三四五六七八九十0-9]{1,2}月[一二三四五六七八九十0-9]{1,2}日|(?:晚上|夜里|清晨|早上)?[零一二三四五六七八九十两0-9]{1,2}点(?:半|[零一二三四五六七八九十0-9]{1,2}分)?)"
)
_PLACE_CUE_RE = re.compile(r"([\u4e00-\u9fff]{2,3}(?:市|港|县))")


def _extract_time_place_cues(ctx: dict[str, Any]) -> tuple[list[str], list[str]]:
    """零 LLM 提取上章时间线与全书规范地名线索，防止 Ch5–Ch10 相对时间与城市名漂移。"""
    time_cues: list[str] = []
    prev_text = str(ctx.get("prev_text") or "")
    for m in _TIME_CUE_RE.findall(prev_text[-1800:]):
        if m not in time_cues:
            time_cues.append(m)
        if len(time_cues) >= 4:
            break

    place_source = "\n".join([
        str(ctx.get("premise") or ""),
        str(ctx.get("characters_text") or ""),
        "\n".join(str(t)[:1200] for t in (ctx.get("prev_texts") or [])[-3:]),
    ])
    counts: dict[str, int] = {}
    for p in _PLACE_CUE_RE.findall(place_source):
        if p in ("这个市", "那个市", "本市"):
            continue
        counts[p] = counts.get(p, 0) + 1
    place_cues = [k for k, _ in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:3]]
    return time_cues, place_cues


def _build_transition_handoff(ctx: dict[str, Any]) -> str:
    """零 LLM 生成章节边界交接与状态转移卡（前置 / 必达 / 严禁 / 时间地名，<= 560 字）。"""
    lines: list[str] = []
    card = ctx.get("card") if isinstance(ctx.get("card"), dict) else {}
    summary = str(ctx.get("summary") or "")
    names = ctx.get("canon_names") or []
    # 只使用当前章卡、已落地原句，不泄露后续章纲；有歧义时留下核对问题。
    effect = str(card.get("effect") or card.get("end_state") or "")
    if effect and re.search("仍[在由留]|留在|手中|保管|持有", effect):
        for item in state_evidence(summary, names)["items"]:
            obj = item["object"]
            if len(obj) >= 2 and obj[-2:] in effect and re.search("取走|带走|拿走|交给|递给", item["quote"]):
                lines.append(f"章纲中「{obj}」交接与章末归属可能矛盾。以可验证的交接为准，写明交付的是什么、原件最后在谁手里。")
                break
    previous = str(ctx.get("prev_text") or "")
    if previous:
        explicit = [x for x in state_evidence(previous, names)["items"] if x["holder"]]
        if explicit:
            lines.append("上章持物线索（转手须有过程）：" + "；".join(
                f"{x['holder']}持有{x['object']}" for x in explicit[-3:]))
        if re.search("走出|跨出|离开|驶离|逃出|飞离|出门", previous[-220:]) and re.search(
                "苏醒|醒来|醒转|睁开眼|仍在|还在|困在|被困", summary[:110]):
            lines.append("上章结尾已有离场动作。先承接离开后的处境，章纲中的旧地点或醒转场面需交代回返或时间变化，不从旧场景重新开局。")
    recent_state = snapshot(ctx.get("prev_text", ""), ctx.get("canon_names"))
    if recent_state:
        lines.append("上章原句（按顺序核实穿着、持有和冷却，不跨场景推定）：" + recent_state[:210])
    if ctx.get("memory_prev_setting"):
        lines.append(f"上章核验场景：{ctx['memory_prev_setting']}")
    if int(ctx.get("chapter_number") or 1) > 1 and ctx.get("prev_text"):
        paras = [p.strip() for p in re.split(r"\n\s*\n", str(ctx["prev_text"])) if p.strip()]
        if paras:
            tail = paras[-1][-160:]
            lines.append(f"上章停笔画面：{tail}")
        recent_tail = str(ctx["prev_text"])[-360:]
        present = [nm for nm in (ctx.get("canon_names") or []) if nm and nm in recent_tail][:6]
        if present:
            lines.append("上章结尾仍在场/被提及：" + "、".join(present))
    time_cues, place_cues = _extract_time_place_cues(ctx)
    if time_cues and not ctx.get("memory_prev_setting_has_time"):
        lines.append("时间承接锚点：上章提及「" + " / ".join(time_cues) + "」，本章“几天前/昨天/几点”须对表一致")
    if place_cues:
        lines.append("地名一致性锚点：" + "、".join(place_cues) + "（勿混写近似市名/地名）")
    start_state = str(card.get("start_state") or "").strip()
    if start_state:
        lines.append(f"前置起点（Pre）：{start_state[:120]}")
    end_state = str(card.get("end_state") or "").strip()
    key_events = [str(x).strip() for x in (card.get("key_events") or []) if str(x).strip()][:3]
    if end_state or key_events:
        must_parts = []
        if key_events:
            must_parts.append("；".join(key_events))
        if end_state:
            must_parts.append(f"结尾须抵达：{end_state[:100]}")
        lines.append("必达变化（Post）：" + " / ".join(must_parts))
    must_avoid = [str(x).strip() for x in (card.get("must_avoid") or []) if str(x).strip()][:4]
    if must_avoid:
        lines.append("严禁越界（Forbid）：" + "；".join(must_avoid))
    if not lines:
        return ""
    return "\n".join(f"- {ln}" for ln in lines)[:580]


def build_v2_draft_prompt(
    ctx: dict[str, Any],
    *,
    short_outline: list[dict[str, str]] | None = None,
    guidance: str = "",
    target_words: int | None = None,
    writer_notes: str = "",
) -> str:
    """拼装精简、低噪音的单次直出用户提示词。"""
    ctx = _writing_context(ctx)
    if ctx.get("blocked_draft"):
        raise BadRequest(draft_notice(ctx["blocked_draft"]))
    words = int(target_words or ctx["target_words"] or 2200)
    lo = max(600, round(words * 0.85))
    hi = round(words * 1.18)

    parts: list[str] = [f"请撰写第{ctx['chapter_number']}章《{ctx['title']}》，目标约 {words} 字（建议 {lo}~{hi} 字，写到目标区间即自然收束，不要明显超写）。"]
    if ctx["premise"]:
        parts.append(f"【作品背景】\n{ctx['premise']}")
    if ctx["perspective"] and not (ctx["card"].get("pov_character")):
        pov_map = {"first": "第一人称", "third": "第三人称限知", "omniscient": "全知视角"}
        parts.append(f"【叙事视角】{pov_map.get(ctx['perspective'], ctx['perspective'])}")
    handoff = _build_transition_handoff(ctx)
    if handoff:
        parts.append(f"【章节交接与状态边界（Pre / Post / Forbid）】\n{handoff}")
    if ctx["card_text"]:
        parts.append(f"【本章设计卡】\n{ctx['card_text']}")
    if ctx["summary"]:
        parts.append(f"【本章剧情概要】\n{ctx['summary']}")
    outline_block = format_short_outline([it for it in (short_outline or [])
                                          if isinstance(it, dict) and it.get("tag") != "避让提示"])
    if outline_block:
        parts.append(f"【写前短细纲（计划参考，非已发生事实）】\n{outline_block}")
    if ctx["characters_text"]:
        parts.append(f"【相关人物与当前状态】\n{ctx['characters_text']}")
    if ctx["world_rules"]:
        parts.append(f"【固定规则】\n{ctx['world_rules']}")
    if ctx.get("epistemic_guard"):
        parts.append(f"【视角与知情边界（读者已知 ≠ 角色已知）】\n{ctx['epistemic_guard']}")
    parts.extend(_format_long_range_memory_blocks(ctx))
    if ctx["prev_text"]:
        parts.append(f"【上一章正文（衔接与连续性依据）】\n{ctx['prev_text']}")
    if ctx.get("core_experience"):
        parts.append("【核心看点】" + ctx["core_experience"])
    if ctx.get("genre_voice_hint"):
        parts.append(f"【题材表达倾向】\n{ctx['genre_voice_hint']}")
    if ctx["style_note"]:
        parts.append(f"【表达风格提示（只影响文气与口吻，不改动事实）】\n{ctx['style_note']}")
    if ctx.get("style_reference"):
        parts.append(f"【样章声线参考（只学叙述口吻与节奏，不抄情节）】\n{ctx['style_reference']}")
    drafting_skill = str((ctx.get("stage_skills") or {}).get("drafting") or "").strip()
    if drafting_skill:
        parts.append(f"【起草阶段写作技能（仅影响表达与技法，不得改动事实或避让边界）】\n{drafting_skill}")
    if guidance.strip():
        parts.append(f"【作者本次要求（最高优先级）】\n{guidance.strip()[:800]}")
    # 近因提醒：本章必埋伏笔（已剥离未来回收真相）、跨章去重备忘与模型专属避坑备忘放在动笔前最后位置
    fs_plan = str(ctx.get("memory_foreshadow_plan") or "")
    must_plant = [ln.strip() for ln in fs_plan.splitlines() if "本章要埋的伏笔" in ln]
    if must_plant:
        parts.append(
            "【本章规划必埋伏笔（务必用具体动作/物件自然带出，勿擅自换成别的物件或提前揭底）】\n"
            + "\n".join(must_plant[:3])
        )
    if ctx.get("freshness_memo"):
        parts.append(f"【跨章去重备忘（零禁用，仅提醒换新表达）】\n{ctx['freshness_memo']}")
    notes_clean = (writer_notes or "").strip()[:300]
    if notes_clean:
        parts.append(f"【当前写作模型专属避坑备忘（动笔前再次留意）】\n{notes_clean}")
    parts.append("请直接开始输出本章小说正文，只交正文。")
    return "\n\n".join(parts)


async def stream_chapter_single_pass(
    ctx: dict[str, Any],
    cfg: TextModelConfig,
    *,
    short_outline: list[dict[str, str]] | None = None,
    guidance: str = "",
    target_words: int | None = None,
    disable_reasoning: bool | None = None,
    on_chunk: Callable[[str], None] | None = None,
    planner: TextModelConfig | None = None,
    reasoning_effort: str | None = None,
) -> AsyncGenerator[str, None]:
    """单次流式直出整章正文。

    支持显式 ``reasoning_effort``（off/low/medium/high/auto）；未传时沿用旧逻辑：
    - 支持 ``reasoning_effort`` → 使用 ``reasoning_effort="low"``；
    - 不可关思考 → 沿用有上限思考参数；
    - 其余情况 → 关思考以保首字与节奏。
    """
    from app.services.text_model import reasoning_extra_for_effort, reasoning_headroom, resolve_reasoning_effort

    if ctx.get("blocked_draft"):
        raise BadRequest(draft_notice(ctx["blocked_draft"]))
    words = int(target_words or ctx["target_words"] or 2200)
    if scene_draft.enabled(ctx):
        material = _scene_materials(ctx, guidance)
        outline = _scene_outline(short_outline, material.previous)
        if not outline:
            outline = await _plan_outline(ctx, planner or cfg, guidance, material)
        system, prompt = material.draft_request(format_short_outline(outline), words, _model_writing_notes(cfg))
    else:
        system = _SLIM_WRITER_SYSTEM
        prompt = build_v2_draft_prompt(
            ctx,
            short_outline=short_outline,
            guidance=guidance,
            target_words=words,
            writer_notes=_model_writing_notes(cfg),
        )
    caps = getattr(cfg, "capabilities", None)
    caps_dict = caps if isinstance(caps, dict) else {}
    extra_body: dict | None = None
    headroom = 0
    raw_effort = reasoning_effort if reasoning_effort is not None else getattr(cfg, "reasoning_effort", None)
    if raw_effort and str(raw_effort).strip().lower() not in ("", "auto"):
        resolved = resolve_reasoning_effort(cfg, str(raw_effort))
        eff_disable = resolved == "off"
        extra_body = reasoning_extra_for_effort(cfg, resolved)
        headroom = reasoning_headroom(resolved)
    elif disable_reasoning is None:
        if caps_dict.get("reasoning_effort_supported") is True:
            eff_disable = False
            extra_body = {"reasoning_effort": "low"}
            headroom = reasoning_headroom("low")
        elif caps_dict.get("disable_thinking") is False:
            eff_disable = False
            extra_body = _bounded_thinking_extra(cfg, 1024)
            headroom = reasoning_headroom("low")
        else:
            eff_disable = True
    else:
        eff_disable = disable_reasoning
        if eff_disable and caps_dict.get("disable_thinking") is False:
            eff_disable = False
            extra_body = _bounded_thinking_extra(cfg, 1024)
            headroom = reasoning_headroom("low")
    base_tokens = max(6144 if not eff_disable else 4096, round(words * (2.8 if not eff_disable else 2.6))) + headroom
    max_tokens = min(LONG_FORM_MAX_TOKENS, base_tokens)
    stream_kwargs: dict[str, Any] = {
        "system_prompt": system,
        "timeout": 300,
        "first_token_timeout": 180,
        "max_tokens": max_tokens,
        "disable_reasoning": eff_disable,
    }
    if extra_body:
        stream_kwargs["extra_body"] = extra_body
    async for delta in stream_with_system(
        [{"role": "user", "content": prompt}],
        cfg,
        **stream_kwargs,
    ):
        if on_chunk:
            on_chunk(delta)
        yield delta


def _fix_reversed_curly_quotes(text: str) -> str:
    """修复单段内成对出现但开闭方向反转的中文弯引号（如“差一点。“）。

    仅在段落内左/右弯引号数量不等、但总数 >0 且为偶数时按左→右交替配对，
    不触碰跨段长引文（单段引号数为奇数）或已配对段落。
    """
    if not text or ("“" not in text and "”" not in text):
        return text
    lines = text.split("\n")
    out: list[str] = []
    for line in lines:
        o = line.count("“")
        c = line.count("”")
        if o != c and (o + c) > 0 and (o + c) % 2 == 0:
            idx = 0
            buf: list[str] = []
            for ch in line:
                if ch in ("“", "”"):
                    buf.append("“" if idx % 2 == 0 else "”")
                    idx += 1
                else:
                    buf.append(ch)
            out.append("".join(buf))
        else:
            out.append(line)
    return "\n".join(out)


def clean_v2_draft_output(raw_body: str) -> str:
    """只做零破坏的基础卫生清理（去代码块围栏、去完全重复段落、修反转弯引号），不做强制拆段。"""
    cleaned = _strip_code_fence(raw_body or "").strip()
    cleaned, _ = dedup_repeated_paragraphs(cleaned)
    cleaned = _fix_reversed_curly_quotes(cleaned)
    return cleaned.strip()


def hygiene_warnings_for_v2(
    body: str,
    *,
    target_words: int | None = None,
    canon_names: list[str] | None = None,
    preserves_figurative: bool = False,
    avoid_terms: list[str] | None = None,
) -> list[dict[str, str]]:
    """后台卫生提示（非阻塞、不自动篡改文风）：引号配对、重复块、长度提示、疑似错名。"""
    warnings: list[dict[str, str]] = []
    text = (body or "").strip()
    if not text:
        return [{"code": "empty", "message": "正文为空"}]

    open_cn = text.count("“")
    close_cn = text.count("”")
    if open_cn != close_cn:
        warnings.append({
            "code": "unclosed_quote",
            "message": f"中文双引号未完全配对（左 {open_cn} 个 / 右 {close_cn} 个）",
        })
    ascii_quotes = text.count('"')
    if ascii_quotes % 2 == 1:
        warnings.append({
            "code": "unclosed_ascii_quote",
            "message": f"半角双引号数量为奇数（{ascii_quotes} 个）",
        })
    elif re.search(r'"[^"\n]*[\u4e00-\u9fff][^"\n]*"', text):
        warnings.append({
            "code": "ascii_quote_style",
            "message": "正文中混入了成对英文半角双引号，建议统一为中文引号“”",
        })

    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    seen: set[str] = set()
    dup_count = 0
    for p in paras:
        if len(p) >= 24:
            if p in seen:
                dup_count += 1
            seen.add(p)
    if dup_count > 0:
        warnings.append({
            "code": "duplicate_block",
            "message": f"存在 {dup_count} 段完全重复的内容",
        })

    if text and text[-1] not in "。！？!?…”」’\"』…—)":
        warnings.append({
            "code": "possible_truncation",
            "message": "章末未以常见句末标点收尾，请确认是否被截断",
        })

    word_count = count_draft_words(text)
    if target_words and target_words > 0:
        if word_count < round(target_words * 0.72):
            warnings.append({
                "code": "short_draft",
                "message": f"当前约 {word_count} 字，明显低于参考目标 {target_words} 字",
            })
        elif word_count > round(target_words * 1.45):
            warnings.append({
                "code": "long_draft",
                "message": f"当前约 {word_count} 字，明显高于参考目标 {target_words} 字",
            })

    if canon_names:
        # 轻量同姓同尾/单字差异提醒（零 LLM，覆盖全部已知人物；跳过「林爷爷→爷爷」类通用称谓尾缀）
        generic_suffixes = {
            "爷爷", "奶奶", "外公", "外婆", "公公", "婆婆", "阿婆", "老太", "老头", "老人",
            "父亲", "母亲", "爸爸", "妈妈", "叔叔", "阿姨", "伯伯", "伯父", "伯母", "姑姑",
            "舅舅", "大爷", "大娘", "大哥", "二哥", "三哥", "大姐", "二姐", "师傅", "师父",
            "老师", "医生", "大夫", "队长", "局长", "主任", "经理", "老板", "掌柜", "管家",
            "先生", "女士", "太太", "夫人", "小姐", "少爷", "老爷", "公子", "姑娘", "丫头",
            "大叔", "大婶", "阿伯", "阿叔", "小哥",
        }
        suspects: list[str] = []
        for name in canon_names[:20]:
            if len(name) < 3 or name in text:
                continue
            suffix = name[1:]
            if suffix in generic_suffixes:
                continue
            if suffix in text and name not in text:
                suspects.append(name)
        if suspects:
            warnings.append({
                "code": "name_check",
                "message": f"请核对规范人名写法：{'、'.join(suspects[:3])}",
            })
    # 零 LLM 比喻扎堆提醒（不阻塞落库；文学/古言声线放宽至 ≥10 处，普通网文 ≥4 处）
    try:
        from app.services.prose_hygiene_lint import scan_prose_slop

        slop = scan_prose_slop(text, names=canon_names, avoid_terms=avoid_terms)
        sim_n = int(slop.get("simile_count") or 0)
        sim_limit = 10 if preserves_figurative else 4
        if sim_n >= sim_limit:
            warnings.append({
                "code": "simile_density",
                "message": f"本章检出约 {sim_n} 处比喻（像/仿佛/如同/……般），可用「扫一遍套话」按需微修",
            })
        avoid_hits = [f["title"].replace("样章避用套话：", "") for f in slop.get("findings") or [] if f.get("category") == "avoid_term"]
        if avoid_hits:
            warnings.append({
                "code": "avoid_term",
                "message": f"命中样章未出现的套话：{'、'.join(avoid_hits[:4])}",
            })
        if not preserves_figurative:
            paras_all = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
            if paras_all:
                avg_p = sum(len(p) for p in paras_all) / len(paras_all)
                bricks = sum(1 for p in paras_all if len(p) > 160)
                if avg_p > 75 or bricks >= 2:
                    warnings.append({
                        "code": "brick_paragraphs",
                        "message": f"段落偏长（段均 {avg_p:.0f} 字，超过 160 字的大段 {bricks} 处），建议拆短提升可读性",
                    })
            if len(text) >= 800:
                q_chars = sum(len(q) for q in re.findall(r"“([^”]+)”", text))
                q_ratio = q_chars / max(1, len(re.sub(r"\s+", "", text)))
                if q_ratio < 0.08:
                    warnings.append({
                        "code": "low_dialogue",
                        "message": f"本章对话占比较低（约 {q_ratio * 100:.1f}%），若非刻意独白建议补充面对面交谈推进",
                    })
            tail = text.strip()[-160:]
            if re.search(
                r"像在对自己说话|自言自语|(?:声音很轻|低声)(?:[，,][^。！？\n]{0,10})?[“「]|[他她]开始(?:想|怀疑|明白|意识到)|[他她]不知道的是|这一刻.{0,4}明白|从这一刻起|才刚刚开始",
                tail,
            ):
                warnings.append({
                    "code": "ai_ending_summary",
                    "message": "章末疑似出现 AI 式总结/自言自语点题句，建议直接停在具体动作或对方一句话上",
                })
    except Exception:  # noqa: BLE001
        pass
    return warnings


_QUOTE_NORM_MAP = str.maketrans({
    "“": '"', "”": '"', "‘": "'", "’": "'",
    "「": '"', "」": '"', "『": '"', "』": '"',
    ",": "，", ".": "。", ":": "：", ";": "；", "!": "！", "?": "？",
})


def _norm_with_offsets(text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    offsets: list[int] = []
    for idx, ch in enumerate(text):
        if ch.isspace():
            continue
        chars.append(ch.translate(_QUOTE_NORM_MAP))
        offsets.append(idx)
    return "".join(chars), offsets


def _locate_quote_in_text(body: str, quote: str) -> tuple[bool, int, int, str]:
    """在正文中核验原文引用并返回 (是否命中, start, end, 规范引用文本)。

    四层零 LLM 定位（始终返回 body 内逐字切片，保证后续改段偏移严丝合缝）：
    1. 精确匹配 / 去首尾引号；
    2. 忽略空白与中英文标点/引号差异；
    3. 省略号分段锚点（≥2 段且顺序跨度 ≤320 字）；
    4. 唯一高重合句（中文二元词 recall ≥0.72 且至少 4 个词重合，平局不猜）。
    """
    q = (quote or "").strip()
    if not q or len(q) < 4:
        return False, -1, -1, q
    pos = body.find(q)
    if pos != -1:
        return True, pos, pos + len(q), q
    # 1. 去首尾引号
    q_stripped = q.strip("「」『』“”\"' ")
    if len(q_stripped) >= 4:
        pos = body.find(q_stripped)
        if pos != -1:
            return True, pos, pos + len(q_stripped), q_stripped
    # 2. 标点/引号/空白归一化（保持原始偏移映射）
    q_norm, _ = _norm_with_offsets(q_stripped or q)
    if len(q_norm) >= 4:
        b_norm, b_offsets = _norm_with_offsets(body)
        npos = b_norm.find(q_norm)
        if npos != -1:
            start = b_offsets[npos]
            end = b_offsets[npos + len(q_norm) - 1] + 1
            return True, start, end, body[start:end]
    # 3. 省略号分段锚点（模型缩略长句常见：「前半……后半」）
    parts = [p.strip("「」『』“”\"' ") for p in re.split(r"……|\.{3,}|…+", q) if len(p.strip("「」『』“”\"' ")) >= 4]
    if len(parts) >= 2:
        first_s = body.find(parts[0])
        if first_s != -1:
            cur = first_s + len(parts[0])
            ok_chain = True
            last_e = cur
            for part in parts[1:]:
                nxt = body.find(part, cur, first_s + 320)
                if nxt == -1:
                    ok_chain = False
                    break
                cur = nxt + len(part)
                last_e = cur
            if ok_chain and last_e > first_s:
                return True, first_s, last_e, body[first_s:last_e]
    # 4. 唯一高重合句兜底（绝不放过明显幻觉，平局/低重合一律拒绝）
    q_bg = {q[i:i + 2] for i in range(len(q) - 1) if re.fullmatch(r"[\u4e00-\u9fff]{2}", q[i:i + 2])}
    if len(q_bg) >= 4:
        candidates: list[tuple[int, float, int, int, str]] = []
        for m in re.finditer(r"[^。！？\n]+[。！？]?", body):
            sent = m.group(0).strip()
            if len(sent) < 6 or len(sent) > 220:
                continue
            s_bg = {sent[i:i + 2] for i in range(len(sent) - 1) if re.fullmatch(r"[\u4e00-\u9fff]{2}", sent[i:i + 2])}
            overlap = len(q_bg & s_bg)
            ratio = overlap / len(q_bg)
            if overlap >= 4 and ratio >= 0.72:
                s_start = m.start() + (len(m.group(0)) - len(m.group(0).lstrip()))
                s_end = s_start + len(sent)
                candidates.append((overlap, ratio, s_start, s_end, sent))
        if len(candidates) == 1:
            _, _, s_start, s_end, sent = candidates[0]
            return True, s_start, s_end, sent
        if len(candidates) > 1:
            candidates.sort(key=lambda x: (-x[0], -x[1]))
            if candidates[0][0] > candidates[1][0] or candidates[0][1] - candidates[1][1] >= 0.15:
                _, _, s_start, s_end, sent = candidates[0]
                return True, s_start, s_end, sent
    return False, -1, -1, q


async def review_chapter_evidence(
    ctx: dict[str, Any],
    chapter_text: str,
    cfg: TextModelConfig,
) -> dict[str, Any]:
    """举证式客观一致性审稿（review 阶段允许思考，强制校验原文引用）。"""
    body = (chapter_text or "").strip()
    if len(body) < 40:
        raise BadRequest("正文过短，无法进行审稿")

    evidence_blocks: list[str] = [f"【待审章节】第{ctx['chapter_number']}章《{ctx['title']}》"]
    handoff = _build_transition_handoff(ctx)
    if handoff:
        evidence_blocks.append(f"【章节交接与状态边界（Pre / Post / Forbid）】\n{handoff}")
    if ctx["card_text"]:
        evidence_blocks.append(f"【本章设计卡】\n{ctx['card_text']}")
    if ctx["summary"]:
        evidence_blocks.append(f"【章纲目标】\n{ctx['summary']}")
    if ctx["characters_text"]:
        evidence_blocks.append(f"【人物状态】\n{ctx['characters_text']}")
    if ctx["world_rules"]:
        evidence_blocks.append(f"【世界规则】\n{ctx['world_rules']}")
    if ctx.get("epistemic_guard"):
        evidence_blocks.append(f"【知情边界（核查是否提前泄底）】\n{ctx['epistemic_guard']}")
    evidence_blocks.extend(_format_long_range_memory_blocks(ctx))
    if ctx.get("author_docs"):
        evidence_blocks.append(f"【作者资料（独立来源：CraftDoc）】\n{str(ctx['author_docs'])[:900]}")
    if ctx["prev_text"]:
        evidence_blocks.append(f"【上一章已保存原文（依据）】\n{ctx['prev_text']}")
    if ctx["upcoming_preview"]:
        evidence_blocks.append(f"【后续章节预告（用于检查提前剧透）】\n{ctx['upcoming_preview']}")
    review_skill = str((ctx.get("stage_skills") or {}).get("review") or "").strip()
    if review_skill:
        evidence_blocks.append(f"【审稿补充核查项（仅关注客观矛盾，不做文风打分）】\n{review_skill}")
    evidence_blocks.append(f"【待审正文】\n{body[:18000]}")

    try:
        raw = await _complete_with_bounded_thinking(
            [
                {"role": "system", "content": _EVIDENCE_REVIEW_SYSTEM},
                {"role": "user", "content": "\n\n".join(evidence_blocks)},
            ],
            cfg,
            timeout=120,
            max_tokens=4600,
            budget_tokens=1024,
        )
    except EmptyModelResponse as exc:
        raise UpstreamError("举证审稿返回空内容，请重试") from exc
    try:
        parsed = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        logger.warning("举证审稿 JSON 解析失败 ch=%s: %s", ctx["chapter_number"], exc)
        raise UpstreamError("举证审稿格式异常，请重试") from exc

    allowed_cats = {"continuity", "character", "blueprint", "recap", "logic"}
    findings: list[dict[str, Any]] = []
    dropped_unverified = 0
    for idx, item in enumerate(parsed.get("findings") or []):
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "logic").strip().lower()
        if cat not in allowed_cats:
            cat = "logic"
        sev = str(item.get("severity") or "warning").strip().lower()
        if sev not in ("error", "warning"):
            sev = "warning"
        quote = str(item.get("quote") or "").strip()
        desc = " ".join(str(item.get("description") or "").split())[:400]
        suggestion = " ".join(str(item.get("suggestion") or "").split())[:260]
        title = " ".join(str(item.get("title") or "").split())[:40] or "待核对问题"
        if not desc:
            continue
        verified, start, end, matched_quote = _locate_quote_in_text(body, quote)
        if not verified:
            # 没在正文逐字命中的引用：蓝图遗漏类保留为待确认 warning，其余疑似幻觉直接过滤
            if cat == "blueprint":
                sev = "warning"
                matched_quote = ""
            else:
                dropped_unverified += 1
                continue
        findings.append({
            "id": f"ev-{idx + 1}-{uuid.uuid4().hex[:6]}",
            "category": cat,
            "severity": sev,
            "title": title,
            "quote": matched_quote,
            "description": desc,
            "suggestion": suggestion,
            "verified": verified,
            "start": start,
            "end": end,
        })

    anchor_text = "\n".join(
        str(ctx.get(k) or "") for k in ("premise", "world_rules", "characters_text", "summary", "card_text", "prev_text")
    )
    for item in check_continuity(
        body,
        ctx.get("prev_texts", []),
        ctx.get("canon_names", []),
        ctx.get("future_locations", {}),
        anchor_text=anchor_text,
    ):
        if any(
            f["quote"] and (f["quote"] in item["quote"] or item["quote"] in f["quote"])
            for f in findings
        ):
            continue
        start = body.index(item["quote"])
        findings.append({**item, "id": f"ev-{uuid.uuid4().hex[:10]}", "verified": True,
                         "start": start, "end": start + len(item["quote"])})
    if not findings and dropped_unverified:
        # 模型声称有矛盾却无法定位，不向用户显示已通过，也不提供无依据的改文动作。
        raise UpstreamError("审稿返回的引用均无法在原文中定位，请重新审稿或换用其他审稿模型")
    if not findings:
        findings.append({
            "id": f"ev-pass-{uuid.uuid4().hex[:6]}",
            "category": "pass",
            "severity": "pass",
            "title": "未发现客观矛盾",
            "quote": "",
            "description": str(parsed.get("summary") or "对照前文、设计卡与人物状态，未检出有原文证据支持的客观冲突。").strip()[:260],
            "suggestion": "",
            "verified": True,
            "start": -1,
            "end": -1,
        })

    summary = str(parsed.get("summary") or "").strip()
    issue_count = sum(1 for f in findings if f.get("severity") != "pass")
    if issue_count > 0:
        if dropped_unverified > 0:
            # 过滤了无原文依据的引用后，避免摘要仍写“两处”与实际明细条数打架。
            summary = f"保留 {issue_count} 条可定位问题（另过滤 {dropped_unverified} 条无原文依据引用）"
        elif not summary or not parsed.get("findings"):
            summary = f"发现 {issue_count} 处需要核对的连续性或数字问题"
    return {
        "chapter": ctx["chapter_number"],
        "summary": (summary or "未发现客观矛盾")[:200],
        "findings": findings,
        "dropped_unverified": dropped_unverified,
        "hygiene": [] if ctx.get("length_type") == "script" else hygiene_warnings_for_v2(
            body,
            target_words=ctx["target_words"],
            canon_names=ctx["canon_names"],
        ),
    }


def _find_target_paragraph_span(body: str, quote: str) -> tuple[int, list[re.Match[str]]]:
    """定位引用所在的段落索引，并返回全部段落 match 列表。"""
    matches = list(re.finditer(r"[^\n]+(?:\n(?!\s*\n)[^\n]+)*", body))
    if not matches:
        raise BadRequest("正文为空，无法定位段落")
    q = (quote or "").strip()
    target_idx = -1
    if q:
        q_pos = body.find(q)
        if q_pos == -1:
            q_strip = q.strip("「」“”\"' ")
            if len(q_strip) >= 4:
                q_pos = body.find(q_strip)
        if q_pos != -1:
            for i, m in enumerate(matches):
                if m.start() <= q_pos < m.end():
                    target_idx = i
                    break
    if target_idx == -1:
        raise BadRequest("未能在当前正文中定位该引用原句，请先刷新或核对正文是否已改动")
    return target_idx, matches


def _find_target_paragraph(body: str, quote: str) -> tuple[int, int, int, str, str, str]:
    """兼容接口：返回 (para_index, start_offset, end_offset, before_para, prev_para, next_para)。"""
    target_idx, matches = _find_target_paragraph_span(body, quote)
    m = matches[target_idx]
    prev_p = matches[target_idx - 1].group(0).strip() if target_idx > 0 else ""
    next_p = matches[target_idx + 1].group(0).strip() if target_idx + 1 < len(matches) else ""
    return target_idx, m.start(), m.end(), m.group(0), prev_p, next_p


async def refine_paragraph_for_finding(
    ctx: dict[str, Any],
    chapter_text: str,
    *,
    quote: str,
    description: str,
    suggestion: str,
    cfg: TextModelConfig,
) -> dict[str, Any]:
    """针对单条举证问题生成最小修改候选（必要时连带前后紧邻残句段，绝不自动落库）。"""
    body = chapter_text or ""
    p_idx, matches = _find_target_paragraph_span(body, quote)
    prev_m = matches[p_idx - 1] if p_idx > 0 else None
    cur_m = matches[p_idx]
    next_m = matches[p_idx + 1] if p_idx + 1 < len(matches) else None

    user_parts = [f"【审稿问题】{description.strip()[:400]}"]
    if suggestion.strip():
        user_parts.append(f"【最小修改方向】{suggestion.strip()[:260]}")
    for label, key, limit in (
        ("本章概要", "summary", 300),
        ("相关人物", "characters_text", 500),
        ("世界规则", "world_rules", 350),
    ):
        val = str(ctx.get(key) or "").strip()
        if val:
            user_parts.append(f"【{label}】\n{val[:limit]}")
    if ctx["prev_text"]:
        user_parts.append(f"【前文依据（片段，供核对）】\n{ctx['prev_text'][-1200:]}")
    if prev_m:
        user_parts.append(f"【前一段（默认不动，仅在存在悬空承接/矛盾时设 include_prev=true）】\n{prev_m.group(0)}")
    user_parts.append(f"【待修改段落】\n{cur_m.group(0)}")
    if next_m:
        user_parts.append(f"【后一段（默认不动，仅在存在悬空承接/矛盾残句时设 include_next=true）】\n{next_m.group(0)}")
    refine_skill = str((ctx.get("stage_skills") or {}).get("refine") or "").strip()
    if refine_skill:
        user_parts.append(f"【修稿阶段技能提示】\n{refine_skill}")

    try:
        raw = await _complete_with_bounded_thinking(
            [
                {"role": "system", "content": _REFINE_PARAGRAPH_SYSTEM},
                {"role": "user", "content": "\n\n".join(user_parts)},
            ],
            cfg,
            timeout=90,
            max_tokens=2048,
            budget_tokens=512,
        )
    except EmptyModelResponse as exc:
        raise UpstreamError("单段修订返回空内容，请重试") from exc

    include_prev = False
    include_next = False
    after_para = ""
    try:
        parsed = parse_llm_json(raw, expect=dict)
        include_prev = bool(parsed.get("include_prev")) and prev_m is not None
        include_next = bool(parsed.get("include_next")) and next_m is not None
        after_para = str(parsed.get("after") or "").strip()
    except LLMJSONParseError as exc:
        fallback = _strip_code_fence(raw or "").strip()
        if not fallback or fallback[0] in "{[":
            logger.warning("单段修订 JSON 解析失败: %s", exc)
            raise UpstreamError("单段修订返回格式异常，请重试") from exc
        after_para = fallback

    if not after_para:
        raise UpstreamError("单段修订结果为空，请重试")

    start_idx = p_idx - 1 if include_prev else p_idx
    end_idx = p_idx + 1 if include_next else p_idx
    start = matches[start_idx].start()
    end = matches[end_idx].end()
    before_span = body[start:end]

    return {
        "paragraph_index": start_idx,
        "span_paragraphs": end_idx - start_idx + 1,
        "include_prev": include_prev,
        "include_next": include_next,
        "start_offset": start,
        "end_offset": end,
        "quote": quote,
        "before": before_span,
        "after": after_para,
    }


async def generate_story_branches(
    ctx: dict[str, Any],
    cfg: TextModelConfig,
    *,
    guidance: str = "",
    avoid_labels: list[str] | None = None,
) -> dict[str, Any]:
    """生成 3 条差异明显的本章走向推演卡（可转为短细纲，绑定前章哈希以便感知过期）。"""
    payload = _assemble_planning_payload(ctx, guidance=guidance)
    if avoid_labels:
        cleaned_avoid = [str(x).strip()[:20] for x in avoid_labels if str(x).strip()][:8]
        if cleaned_avoid:
            payload += "\n\n【避开已看过的切入路线】\n请换不同视角/阻力/转折，不要重复：" + "、".join(cleaned_avoid)

    try:
        raw = await _complete_with_bounded_thinking(
            [
                {"role": "system", "content": _BRANCH_IDEAS_SYSTEM},
                {"role": "user", "content": payload},
            ],
            cfg,
            timeout=90,
            max_tokens=3200,
            budget_tokens=1024,
        )
    except EmptyModelResponse as exc:
        raise UpstreamError("走向推演返回空内容，请重试") from exc
    try:
        parsed = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        logger.warning("走向推演 JSON 解析失败 ch=%s: %s", ctx["chapter_number"], exc)
        raise UpstreamError("走向推演格式异常，请重试") from exc

    branches: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed.get("branches") or []):
        if not isinstance(item, dict):
            continue
        label = " ".join(str(item.get("label") or "").split())[:20] or f"方案 {idx + 1}"
        summary = " ".join(str(item.get("summary") or "").split())[:90]
        raw = item.get("bullets") or []
        bullets = normalize_short_outline([
            {"text": b} if isinstance(b, str) else
            {**b, "text": b.get("text") or b.get("content") or b.get("point") or ""}
            for b in raw if isinstance(b, (str, dict))
        ] if isinstance(raw, list) else [])
        if not bullets:
            bullets = normalize_short_outline([
                {"tag": tag, "text": item.get(key) or ""}
                for tag, key in (("原目标", "summary"), ("行动转折", "twist"), ("结尾状态", "ending_hook"))
                if isinstance(item.get(key), str)
            ])
        if not bullets:
            continue
        branches.append({
            "id": f"br-{idx + 1}-{uuid.uuid4().hex[:6]}",
            "label": label,
            "summary": summary,
            "twist": " ".join(str(item.get("twist") or "").split())[:80],
            "ending_hook": " ".join(str(item.get("ending_hook") or "").split())[:80],
            "risk": " ".join(str(item.get("risk") or "").split())[:80],
            "bullets": bullets[:5],
        })
        if len(branches) >= 3:
            break
    if not branches:
        raise UpstreamError("未生成有效走向方案，请重试")
    return {
        "chapter": ctx["chapter_number"],
        "prev_chapter_sha256": str(ctx.get("prev_chapter_sha256") or ""),
        "branches": branches,
    }


async def adjust_chapter_length(
    ctx: dict[str, Any],
    chapter_text: str,
    cfg: TextModelConfig,
    *,
    target_words: int | None = None,
    direction: str | None = None,
) -> dict[str, Any]:
    """非破坏性字数微调 Diff：仅扩写/精简 1~2 处已有场景，绝不自动覆盖正文。"""
    body = (chapter_text or "").strip()
    if len(body) < 80:
        raise BadRequest("正文过短，无法进行局部字数微调")
    words = count_draft_words(body)
    goal = int(target_words or ctx["target_words"] or 2200)
    mode = direction if direction in ("expand", "trim") else ("expand" if words < goal else "trim")
    delta = abs(goal - words)
    approx = max(180, min(650, delta))

    instruction = (
        f"当前约 {words} 字，参考目标 {goal} 字（模式：expand，建议局部自然增补约 {approx} 字）。"
        "请挑选 1~2 段过于简略的已有交锋或动作段落做扩写。"
        if mode == "expand"
        else f"当前约 {words} 字，参考目标 {goal} 字（模式：trim，建议局部自然精简约 {approx} 字）。"
        "请挑选 1~2 段偏啰嗦的解释/复述/寒暄段落做收束。"
    )
    user_parts = [instruction]
    if ctx["card_text"]:
        user_parts.append(f"【本章设计卡（严禁偏离）】\n{ctx['card_text']}")
    user_parts.append(f"【待调整正文】\n{body[:16000]}")

    try:
        raw = await complete_chat(
            [
                {"role": "system", "content": _LENGTH_ADJUST_SYSTEM},
                {"role": "user", "content": "\n\n".join(user_parts)},
            ],
            cfg,
            timeout=90,
            max_tokens=3000,
            disable_reasoning=True,
        )
    except EmptyModelResponse as exc:
        raise UpstreamError("字数微调返回空内容，请重试") from exc
    try:
        parsed = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        raise UpstreamError("字数微调结果格式异常，请重试") from exc

    before = str(parsed.get("before") or "").strip()
    after = str(parsed.get("after") or "").strip()
    note = " ".join(str(parsed.get("note") or "").split())[:160]
    if not before or not after:
        raise UpstreamError("字数微调未能生成有效修改片段，请重试")
    if body.find(before) == -1:
        # 兜底：若模型轻微改了首尾换行，按段落锚定首句
        raise UpstreamError("微调定位的原文片段与当前正文不一致，请重试")

    return {
        "direction": mode,
        "current_words": words,
        "target_words": goal,
        "before": before,
        "after": after,
        "note": note or ("已生成局部扩写对比" if mode == "expand" else "已生成局部精简对比"),
    }


_POLISH_SLOP_SYSTEM = """你是中文小说表达打磨编辑。请对给出的【待修改段落】做最小范围的外科手术式修改，仅消除【问题说明】指出的重复比喻、高频口癖、“不是…是…”连发或雷同收尾。

只输出 JSON 对象（不要 markdown 代码块或额外解释）：
{
  "after": "修改后的该段纯文本",
  "note": "一句话说明改法"
}

要求：
1. 100% 保留原有剧情事实、人物选择、因果与信息量，不得凭空新增情节或秘密；
2. 把套话/复用比喻换成朴素白描、具体动作或贴合人物性格的反应；
3. 尽量保持原段长短与口吻，只动需要改的那句，不要整段重写成另一种文风。"""


async def polish_paragraph_for_slop(
    ctx: dict[str, Any],
    chapter_text: str,
    *,
    quote: str,
    reason: str,
    cfg: TextModelConfig,
) -> dict[str, Any]:
    """针对单条表达去重/套话提醒生成快速单段 Diff（关思考，绝不自动覆盖）。"""
    body = chapter_text or ""
    p_idx, matches = _find_target_paragraph_span(body, quote)
    cur_m = matches[p_idx]
    before_para = cur_m.group(0)

    user_parts = [
        f"【问题说明】{reason.strip()[:300]}",
        f"【待修改句】{quote.strip()[:200]}",
    ]
    if ctx.get("genre_voice_hint"):
        user_parts.append(f"【题材表达倾向】{ctx['genre_voice_hint']}")
    if ctx.get("style_note"):
        user_parts.append(f"【本书文风】{str(ctx['style_note'])[:240]}")
    if ctx.get("freshness_memo"):
        user_parts.append(f"【去重备忘（勿换成下面已用过的比喻/口癖）】\n{str(ctx['freshness_memo'])[:400]}")
    if ctx.get("prev_text"):
        user_parts.append(f"【上章末尾（核对连续性，勿重复画面）】\n{str(ctx['prev_text'])[-450:]}")
    user_parts.append(f"【待修改段落】\n{before_para}")

    try:
        raw = await complete_chat(
            [
                {"role": "system", "content": _POLISH_SLOP_SYSTEM},
                {"role": "user", "content": "\n\n".join(user_parts)},
            ],
            cfg,
            timeout=60,
            max_tokens=1600,
            disable_reasoning=True,
        )
    except EmptyModelResponse as exc:
        raise UpstreamError("表达微修返回空内容，请重试") from exc

    note = ""
    try:
        parsed = parse_llm_json(raw, expect=dict)
        after_para = str(parsed.get("after") or "").strip()
        note = " ".join(str(parsed.get("note") or "").split())[:120]
    except LLMJSONParseError as exc:
        fallback = _strip_code_fence(raw or "").strip()
        if not fallback or fallback[0] in "{[":
            logger.warning("表达微修 JSON 解析失败: %s", exc)
            raise UpstreamError("表达微修返回格式异常，请重试") from exc
        after_para = fallback

    if not after_para:
        raise UpstreamError("表达微修结果为空，请重试")

    return {
        "paragraph_index": p_idx,
        "span_paragraphs": 1,
        "include_prev": False,
        "include_next": False,
        "start_offset": cur_m.start(),
        "end_offset": cur_m.end(),
        "quote": quote,
        "before": before_para,
        "after": after_para,
        "note": note or "已替换重复/套话表达，保留原事实",
    }


_BATCH_TRIM_SIMILE_SYSTEM = """你是克制的小说文字编辑。任务：仅将给出段落中的多余比喻（“像…/仿佛…/如同…/……般”）改成直白动作、感官白描或具体状态，保留全部事实、人物、数字、对话和推进。
硬要求：
1. 对话引号“”内的台词原则上原样保留，不要改写人物说的话。
2. 不要新增情节、解释或新比喻，不要把短段拉长。
3. 严格输出 JSON：{"rewrites":[{"id":0,"after":"改后完整段落"}]}。"""


async def auto_trim_excess_similes(
    ctx: dict[str, Any],
    body: str,
    cfg: TextModelConfig,
    *,
    threshold: int = 8,
    max_paragraphs: int = 6,
) -> tuple[str, int]:
    """当单章明喻明显扎堆（≥threshold）时，一次快呼（关思考）仅轻修最密段落。

    可通过环境变量 LAZILY_AUTO_TRIM_SIMILES=0 关闭；任何异常/校验未过均保留原段。
    """
    import os

    if os.getenv("LAZILY_AUTO_TRIM_SIMILES", "1").strip().lower() in ("0", "false", "off", "no"):
        return body, 0
    if ctx.get("preserves_figurative"):
        return body, 0
    if not body or not body.strip():
        return body, 0

    from app.services.prose_hygiene_lint import _extract_similes

    paras = list(re.finditer(r"[^\n]+", body))
    scored: list[tuple[int, int, re.Match[str]]] = []
    running = 0
    for idx, m in enumerate(paras):
        text = m.group(0)
        sim_n = len(_extract_similes(text))
        if sim_n <= 0:
            continue
        running += sim_n
        # 保留章内最初的 1~2 处自然比喻，仅从超出部分开始挑段轻修
        if running <= 2:
            continue
        scored.append((sim_n, idx, m))

    total_sim = sum(len(_extract_similes(m.group(0))) for m in paras)
    if total_sim < threshold or not scored:
        return body, 0

    # 按单段比喻数降序挑出最多 max_paragraphs 段
    targets = sorted(scored, key=lambda x: (-x[0], x[1]))[:max_paragraphs]
    targets.sort(key=lambda x: x[1])
    items_prompt = "\n\n".join(
        f"【id={pos}（含 {sim_n} 处比喻）】\n{m.group(0)}"
        for pos, (sim_n, _, m) in enumerate(targets)
    )
    user_parts = [f"【本章原总比喻数】{total_sim} 处，请把下面段落里的装饰性比喻尽量改成直白动作或感官白描。"]
    if ctx.get("genre_voice_hint"):
        user_parts.append(f"【表达倾向】{ctx['genre_voice_hint']}")
    user_parts.append(items_prompt)

    try:
        raw = await complete_chat(
            [
                {"role": "system", "content": _BATCH_TRIM_SIMILE_SYSTEM},
                {"role": "user", "content": "\n\n".join(user_parts)},
            ],
            cfg,
            timeout=60,
            max_tokens=3000,
            disable_reasoning=True,
        )
        parsed = parse_llm_json(raw, expect=dict)
        rewrites = parsed.get("rewrites")
        if not isinstance(rewrites, list):
            return body, 0
    except Exception as exc:  # noqa: BLE001
        logger.warning("自动轻修比喻跳过: %s", exc)
        return body, 0

    replacements: list[tuple[int, int, str]] = []
    trimmed = 0
    for entry in rewrites:
        if not isinstance(entry, dict):
            continue
        pos = entry.get("id")
        if not isinstance(pos, int) or not (0 <= pos < len(targets)):
            continue
        old_sim_n, _, m = targets[pos]
        orig = m.group(0)
        after = str(entry.get("after") or "").strip()
        if not after or "\n" in after or after[0] in "{[":
            continue
        if len(after) < max(4, int(len(orig) * 0.55)) or len(after) > int(len(orig) * 1.45) + 8:
            continue
        if orig.count("“") == orig.count("”") and after.count("“") != after.count("”"):
            continue
        new_sim_n = len(_extract_similes(after))
        if new_sim_n >= old_sim_n:
            continue
        replacements.append((m.start(), m.end(), after))
        trimmed += old_sim_n - new_sim_n

    if not replacements:
        return body, 0

    # 从后往前替换避免偏移错位
    new_body = body
    for start, end, after in sorted(replacements, key=lambda x: x[0], reverse=True):
        new_body = new_body[:start] + after + new_body[end:]
    return _fix_reversed_curly_quotes(new_body), trimmed


async def auto_review_and_repair_v2(
    ctx: dict[str, Any],
    body: str,
    *,
    review_cfg: TextModelConfig,
    revise_cfg: TextModelConfig,
    max_repairs: int = 3,
) -> tuple[str, dict[str, Any] | None, int]:
    """单轮「举证审稿 → 漂移核验 → 局部自动修稿」（借鉴 Pagekin PR #1473）。

    只修 verified 且 severity=='error' 的硬伤（最多 max_repairs 处，绝不死循环）：
    每处修订前重新在当前 body 里定位原句（drift check），已失效/已修改段落自动跳过。
    可通过 LAZILY_AUTO_REVIEW_REPAIR=0 关闭；任何异常均保住原稿返回。
    """
    import os

    if os.getenv("LAZILY_AUTO_REVIEW_REPAIR", "1").strip().lower() in ("0", "false", "off", "no"):
        return body, None, 0
    if not body or len(body.strip()) < 200:
        return body, None, 0

    try:
        review = await review_chapter_evidence(ctx, body, review_cfg)
    except Exception as exc:  # noqa: BLE001 审稿失败绝不丢掉已生成的正文，但也绝不静默伪装已通过
        logger.warning("写后自动举证审稿跳过 ch=%s: %s", ctx.get("chapter_number"), exc)
        return body, {
            "chapter": ctx.get("chapter_number"),
            "summary": f"自动审稿未完成：{exc}",
            "findings": [],
            "dropped_unverified": 0,
            "auto_review_failed": True,
            "hygiene": hygiene_warnings_for_v2(
                body,
                target_words=int(ctx.get("target_words") or 0),
                canon_names=ctx.get("canon_names"),
                preserves_figurative=bool(ctx.get("preserves_figurative")),
            ),
        }, 0

    errors = [
        f for f in (review.get("findings") or [])
        if isinstance(f, dict) and f.get("verified") and f.get("severity") == "error" and str(f.get("quote") or "").strip()
    ][:max_repairs]
    if not errors:
        return body, review, 0

    cur_body = body
    repaired = 0
    for finding in errors:
        quote = str(finding.get("quote") or "").strip()
        suggestion = str(finding.get("suggestion") or "")
        # 漂移校验：上一轮修完邻段后，若原句已不再唯一命中当前正文，则跳过避免误改
        ok, _, _, matched = _locate_quote_in_text(cur_body, quote)
        if not ok or cur_body.count(matched) != 1:
            continue
        # 同条审稿若在 suggestion 里点名了别处引号原句（含倒装改述如「抽了两扎现金」↔「现金抽了两扎」），一并修掉避免漏改残句
        targets = [matched]
        other_paras = [
            p.strip() for p in re.split(r"\n+", cur_body)
            if p.strip() and matched not in p
        ]
        for extra in re.findall(r"[“「\"]([^”」\"\n]{4,40})[”」\"]", suggestion):
            ex = extra.strip()
            if not ex or ex in matched or matched in ex:
                continue
            hit_q = ""
            if cur_body.count(ex) == 1:
                hit_q = ex
            else:
                ex_bg = {ex[i:i + 2] for i in range(len(ex) - 1) if re.fullmatch(r"[\u4e00-\u9fff]{2}", ex[i:i + 2])}
                if len(ex_bg) >= 2:
                    scored = [
                        (len(ex_bg & {p[i:i + 2] for i in range(len(p) - 1)}), p)
                        for p in other_paras
                    ]
                    best = [(sc, p) for sc, p in scored if sc >= max(2, len(ex_bg) - 1) and sc / len(ex_bg) >= 0.7]
                    if len(best) == 1:
                        hit_q = best[0][1]
            if hit_q and hit_q not in targets:
                targets.append(hit_q)
        for target_q in targets[:2]:
            ok_t, _, _, matched_t = _locate_quote_in_text(cur_body, target_q)
            if not ok_t or cur_body.count(matched_t) != 1:
                continue
            try:
                cand = await refine_paragraph_for_finding(
                    ctx,
                    cur_body,
                    quote=matched_t,
                    description=str(finding.get("description") or ""),
                    suggestion=suggestion,
                    cfg=revise_cfg,
                )
                s_off = int(cand["start_offset"])
                e_off = int(cand["end_offset"])
                before = str(cand["before"])
                after = str(cand["after"]).strip()
                if (
                    after
                    and len(after) >= 8
                    and cur_body[s_off:e_off] == before
                    and after != before.strip()
                ):
                    cur_body = cur_body[:s_off] + after + cur_body[e_off:]
                    repaired += 1
            except Exception as exc:  # noqa: BLE001 单处修稿失败跳过，不影响其余修订和原稿
                logger.warning("写后自动修稿跳过 ch=%s finding=%s: %s", ctx.get("chapter_number"), finding.get("title"), exc)

    if repaired > 0:
        cur_body = _fix_reversed_curly_quotes(cur_body)
        # 修完后必须真实复核一次，绝不盲目把原 error 删掉假报“已修完”
        try:
            recheck = await review_chapter_evidence(ctx, cur_body, review_cfg)
            rem_findings = list(recheck.get("findings") or [])
            rem_errors = sum(
                1 for f in rem_findings
                if isinstance(f, dict) and f.get("verified") and f.get("severity") == "error"
            )
            review = {
                **recheck,
                "auto_repaired_count": repaired,
                "summary": (
                    f"已自动修订 {repaired} 段，复核仍有 {rem_errors} 处冲突待核对"
                    if rem_errors
                    else f"已自动修订 {repaired} 段并复核通过"
                    + (f"（另 {len(rem_findings)} 条提醒）" if rem_findings else "")
                ),
            }
        except Exception as exc:  # noqa: BLE001 复核失败则保留原 findings 并如实标未复核
            logger.warning("写后自动修稿复核跳过 ch=%s: %s", ctx.get("chapter_number"), exc)
            review = {
                **review,
                "auto_repaired_count": repaired,
                "auto_repair_unverified": True,
                "summary": f"已自动修订 {repaired} 段，但复核未完成，请核对原审稿项",
            }
    return cur_body, review, repaired
