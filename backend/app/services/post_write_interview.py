"""读后访谈与大纲梳理服务（写了前 3~5 章正文后再定纲 / 对齐修订旧大纲）。

设计原则（不猜测作者写作段位、绝不为凑轮次硬问）：
1. 世界观与职级边界锁定：锁定 `world_tone` 与主角当下身份权限，不乱塞外挂或越职级选项。
2. 五维支撑体检驱动（0~2 问）：先审计动机/对手压迫/职级筹码/章尾推力/配角或原纲偏差，
   有支撑的维度一字不问；`first_question` 附带 `why_ask` 直击最虚的那根柱子。
3. 可选、可直说、也可先看草稿再改：作者只要文字交代清楚即刻收口；也支持在问答外
   直接口述后续打算（`direct_plan`），或先出一版大纲预览再看图定向微调（保留手改章节）。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.chapter_text import html_to_text
from app.services.outline_service import parse_outline, serialize_outline
from app.services.story_service import chapter_total_chars, get_bible_word_count, get_story_bible, require_story, save_story_bible
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json
from shared.models.chapter import Chapter

logger = get_logger("services.post_write_interview")

# 单章至少 50 个非空白纯字符才算「已有实质正文」（避开纯标题/空模板占位章，兼顾短章节测试）。
MIN_CHAPTER_CHARS = 50
MAX_POST_QUESTIONS = 2

def _format_existing_outline(nodes: list[dict[str, Any]], blueprint: dict[str, Any] | None) -> list[str]:
    """把 story.plots 或 blueprint.acts 整理成可对比的逐行大纲摘要。"""
    if nodes:
        vol_names = {
            str(n.get("id") or ""): str(n.get("text") or "").strip()
            for n in nodes
            if not n.get("parentId")
        }
        lines: list[str] = []
        idx = 0
        for n in sorted(nodes, key=lambda item: int(item.get("order") or 0)):
            if not n.get("parentId"):
                title = str(n.get("text") or "").strip()
                if title:
                    lines.append(f"[卷] {title}")
                continue
            idx += 1
            text = str(n.get("text") or "").strip()
            parent = vol_names.get(str(n.get("parentId") or ""), "")
            prefix = f"第{idx}章"
            lines.append(f"- {prefix}（{parent}）: {text}" if parent else f"- {prefix}: {text}")
        if lines:
            return lines

    if blueprint and isinstance(blueprint.get("acts"), list):
        lines = []
        for act in blueprint["acts"]:
            vol_name = str(act.get("name") or "").strip()
            if vol_name:
                lines.append(f"[卷] {vol_name}")
            vols = act.get("volumes") or []
            if vols:
                for v in vols:
                    for ch in v.get("chapters") or []:
                        lines.append(
                            f"- 第{ch.get('number') or '?'}章《{ch.get('name') or ''}》：{ch.get('summary') or ch.get('story') or ''}"
                        )
            else:
                for ch in act.get("chapters") or []:
                    lines.append(
                        f"- 第{ch.get('number') or '?'}章《{ch.get('name') or ''}》：{ch.get('summary') or ch.get('story') or ''}"
                    )
        return lines
    return []


def inspect_story_for_post_interview(db: Session, story_id: int) -> dict[str, Any]:
    """聚合作品已写章节、大纲现状与读后访谈记录。"""
    from app.services.blueprint_service import get_story_blueprint

    story = require_story(db, story_id)
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    written: list[dict[str, Any]] = []
    for ch in chapters:
        chars = chapter_total_chars(ch)
        if chars >= MIN_CHAPTER_CHARS:
            written.append({
                "id": ch.id,
                "chapter_number": ch.chapter_number,
                "title": (ch.title or f"第{ch.chapter_number}章").strip(),
                "word_count": chars,
                "plain_text": html_to_text(ch.novel_content or ""),
                "content_source": getattr(ch, "content_source", None),
            })

    existing_nodes = parse_outline(story.plots)
    bp = get_story_blueprint(db, story_id)
    outline_lines = _format_existing_outline(existing_nodes, bp)
    has_outline = bool(existing_nodes) or bool(bp and bp.get("acts"))
    bible = get_story_bible(db, story_id) or {}
    post_meta = bible.get("post_interview") if isinstance(bible.get("post_interview"), dict) else {}

    return {
        "story": story,
        "story_meta": {
            "id": story.id,
            "title": story.title or "未命名作品",
            "description": (story.description or "").strip(),
            "genre": (story.genre or "").strip(),
            "era": (story.era or "").strip(),
            "audience": story.audience or "all",
            "perspective": story.perspective or "third",
            "length_type": story.length_type or "long",
        },
        "written_chapters": written,
        "written_count": len(written),
        "written_chars": sum(item["word_count"] for item in written),
        "has_outline": has_outline,
        "outline_count": len([n for n in existing_nodes if n.get("parentId")]) if existing_nodes else len(outline_lines),
        "has_blueprint": bool(bp and bp.get("acts")),
        "existing_nodes": existing_nodes,
        "existing_outline_lines": outline_lines,
        "post_interview_done": bool(post_meta.get("completed_at")),
        "dismissed_threshold": int(post_meta.get("dismissed_threshold") or 0),
        "recommended_threshold": int(post_meta.get("threshold") or 3),
    }


def _excerpt_written_chapters(written_chapters: list[dict[str, Any]], max_chapters: int = 8) -> str:
    """组装正文阅读样本：保留首尾精彩细节，特别保证最后一章结尾完整用于抓钩子。"""
    picked = written_chapters[:max_chapters]
    blocks: list[str] = []
    last_idx = len(picked) - 1
    for i, ch in enumerate(picked):
        text = ch["plain_text"]
        if i == last_idx:
            # 最新写完的这章优先保开头与结尾悬念
            sample = text if len(text) <= 2200 else (text[:900] + "\n……（中段略）……\n" + text[-1200:])
        else:
            sample = text if len(text) <= 1600 else (text[:950] + "\n……（中段略）……\n" + text[-550:])
        blocks.append(f"### 第{ch['chapter_number']}章《{ch['title']}》（{ch['word_count']}字）\n{sample}")
    return "\n\n".join(blocks)


def _normalize_question(raw_q: Any, default_field: str, default_label: str) -> dict[str, Any]:
    if not isinstance(raw_q, dict):
        raw_q = {}
    options: list[dict[str, str]] = []
    for item in raw_q.get("options") or []:
        if isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            hint = str(item.get("hint") or "").strip()
            if text:
                options.append({"text": text[:90], "hint": hint[:110]})
        elif isinstance(item, str) and item.strip():
            options.append({"text": item.strip()[:90], "hint": ""})
    return {
        "field": str(raw_q.get("field") or default_field).strip()[:40],
        "focus_label": str(raw_q.get("focus_label") or default_label).strip()[:40],
        "why_ask": str(raw_q.get("why_ask") or "").strip()[:160],
        "ask": str(raw_q.get("ask") or "接下来这一章你想往哪个方向破局？").strip()[:220],
        "options": options[:4],
    }


_PREPARE_SYSTEM = """你是「懒懒」，一位跟作者平等共创、只说干货不吹捧的小说策划编辑。
作者刚刚靠手感亲手写完了前几章正文。你要先通读正文（如有旧大纲则一并对照），完成「五维故事支撑体检」，然后**只挑最影响后续 5~8 章能不能顺滑写下去的那 1 个核心缺口发问**。

## 绝对禁止事项
- **绝不评判或猜测作者的「写作水平/新手老手」**——把所有作者一视同仁当作懂自己故事的共创伙伴，禁止说教口吻。
- **严禁世界观水位与职级权限越界**：先从正文锁定 `world_tone`（如「写实古装探案，主角只是值夜司小吏，无超自然外挂」）。所有选项必须严格符合这个能力上限与主角当前的身份/职级资源——不能给底层小吏瞎编「直接下令封锁全城」或突然空降系统金手指。
- **禁止固定模板套话、禁止贴元标签**：不许写「写实推理流：」「情绪流：」这类元标签；不许写 3 个换汤不换药的同质选项。

## 第一步：后台「五维故事支撑体检」（只按正文实锤判断，有支撑的不问）
1. 主角驱动与核心代价（他为什么非冒这个险不可？输了丢什么？）
2. 对手与外部倒计时压力（谁在主动拦他？不行动会有什么具体后果？）
3. 身份权限与破局筹码（以主角目前的真实地位/手里物件，拿什么以弱胜强？）
4. 紧邻第 K 章尾钩承接（下一章第一场戏是否已有明确冲突与行动？）
5. 配角牵引与原纲偏差（已出场配角是否各自带目的，或正文与旧大纲出现分叉？）

找出这五项里**目前最薄弱、最卡后续节奏的 1 项**（若五项都已很稳且有旧大纲分叉，则聚焦分叉点；若五项都很稳也无分叉，设 `pillars_ready=true`，抛 1 组可选高张力走向供作者直接选或直接跳过看大纲）。

## 第二步：输出 1 个精准缺口问题（带明确发问原因）
- `why_ask`：用 1 句大白话点出「为什么现在问这题」（点出前文哪里已经写稳、唯独缺哪一根支撑柱）。
- `ask`：直击具体人名、物件、场面，紧扣未来几章的关键决断。
- `options`：给 3 个互相真正分叉的具体剧情走法（16~36 字，具体动作+结果）：
  - 三路策略必须明显错开（正刚破局 / 暗线反转或信息差反咬 / 人物羁绊代价取舍）。
  - 每条 `hint` 明确写 `推力：…… · 隐患：……`（说清能把后续推向哪里，以及会引发什么新麻烦）。

## 严格输出 JSON（不要 markdown 代码块）
{
  "world_tone": "能力与主角职级/边界锁定（15-40字，含主角身份约束）",
  "protagonist_fact": "主角名、身份、处境（全来自正文实锤）",
  "cast_facts": ["已出场配角与当下关系（最多4条，简短实锤）"],
  "hooks_and_clues": ["前几章已埋核心线索或最新章尾直接悬念钩子（最多4条）"],
  "solid_pillars": ["前几章已经立稳的故事支撑亮点（1-3条）"],
  "weakest_pillar": "当前最需要拍板或补强的一块支撑（20-55字）",
  "pillars_ready": false,
  "chapter_summaries": [
    {"chapter_number": 1, "title": "章名", "summary": "25-45字客观概括该章实际已写内容"}
  ],
  "drift_notes": ["仅当有原大纲且正文产生偏离时写：第X章原计划…但实际写了…；无偏差必须为空数组"],
  "opening_note": "2-3句平等、具体的读后判断：先肯定正文最抓人的实锤，再点明接下来只需补哪一块就可以排大纲",
  "first_question": {
    "field": "missing_support",
    "focus_label": "4-10字阶段核心标签（如：第4章破局筹码 / 对手倒计时压迫 / 原纲分叉裁决）",
    "why_ask": "为什么先问这题（20-55字，说明补上这根柱子后续才立得住）",
    "ask": "具体提问（提及正文真实人名/物件/场面）",
    "options": [
      {"text": "选项1具体走法", "hint": "推力：… · 隐患：…"},
      {"text": "选项2具体走法", "hint": "推力：… · 隐患：…"},
      {"text": "选项3具体走法", "hint": "推力：… · 隐患：…"}
    ]
  }
}"""


async def prepare_post_interview_session(
    ctx: dict[str, Any],
    cfg: TextModelConfig,
) -> dict[str, Any]:
    """读取前 N 章正文 + 原大纲上下文快照，产出事实卡 + 第 1 问。"""
    written = ctx["written_chapters"]
    if not written:
        raise BadRequest("还没有写满实质正文的章节（至少写 1 章以上实质内容再来梳理）")

    mode = "revise" if ctx["has_outline"] else "generate"
    story_meta = ctx["story_meta"]
    excerpt = _excerpt_written_chapters(written)
    outline_block = (
        "\n".join(ctx["existing_outline_lines"][:40])
        if ctx["existing_outline_lines"]
        else "（作者尚未建立大纲，本轮为从正文反推建纲模式）"
    )
    user_prompt = (
        f"作品：《{story_meta['title']}》\n"
        f"元信息：题材={story_meta['genre'] or '未填'} | 时空={story_meta['era'] or '未填'} | "
        f"读者={story_meta['audience']} | 视角={story_meta['perspective']} | 篇幅={story_meta['length_type']}\n"
        f"简介：{story_meta['description'] or '无'}\n"
        f"当前模式：{'对比原大纲进行修订对齐' if mode == 'revise' else '空白建纲（前文未立大纲）'}\n\n"
        f"## 现有大纲参考\n{outline_block}\n\n"
        f"## 作者亲手写出的前 {ctx['written_count']} 章正文\n{excerpt}"
    )

    raw = await complete_chat(
        [
            {"role": "system", "content": _PREPARE_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        cfg,
        timeout=120,
        max_tokens=3000,
        response_format={"type": "json_object"},
        disable_reasoning=True,
    )
    try:
        parsed = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        logger.warning("读后访谈 prepare JSON 解析失败：%s", (raw or "")[:200])
        raise UpstreamError("AI 梳理前文时返回异常，请重试") from exc

    # 保底为每个已写章节提供摘要条目（以数据库实际章节号与标题为准）
    raw_sums = {
        int(item.get("chapter_number")): item
        for item in (parsed.get("chapter_summaries") or [])
        if isinstance(item, dict) and str(item.get("chapter_number") or "").isdigit()
    }
    summaries: list[dict[str, Any]] = []
    for ch in written:
        no = ch["chapter_number"]
        matched = raw_sums.get(no) or {}
        summaries.append({
            "chapter_number": no,
            "title": str(matched.get("title") or ch["title"]).strip() or ch["title"],
            "summary": str(matched.get("summary") or "已完成正文写作。").strip()[:120],
        })

    last_no = written[-1]["chapter_number"]
    pillars_ready = bool(parsed.get("pillars_ready"))
    analysis = {
        "written_count": ctx["written_count"],
        "written_chars": ctx["written_chars"],
        "latest_chapter_number": last_no,
        "mode": mode,
        "world_tone": str(parsed.get("world_tone") or "以已写正文现实基准与主角身份为准").strip()[:120],
        "protagonist_fact": str(parsed.get("protagonist_fact") or "已写正文主角").strip()[:160],
        "cast_facts": [str(x).strip()[:120] for x in (parsed.get("cast_facts") or []) if str(x).strip()][:5],
        "hooks_and_clues": [str(x).strip()[:140] for x in (parsed.get("hooks_and_clues") or []) if str(x).strip()][:5],
        "solid_pillars": [str(x).strip()[:120] for x in (parsed.get("solid_pillars") or []) if str(x).strip()][:4],
        "weakest_pillar": str(parsed.get("weakest_pillar") or "").strip()[:140],
        "pillars_ready": pillars_ready,
        "chapter_summaries": summaries,
        "drift_notes": [str(x).strip()[:160] for x in (parsed.get("drift_notes") or []) if str(x).strip()][:4]
        if mode == "revise"
        else [],
        "existing_outline_lines": ctx["existing_outline_lines"][:30],
    }
    first_q = _normalize_question(
        parsed.get("first_question"),
        default_field="missing_support",
        default_label=f"第{last_no + 1}章核心走向",
    )
    opening_note = str(
        parsed.get("opening_note")
        or f"我已经通读了你写的前 {ctx['written_count']} 章（{ctx['written_chars']} 字）。前文线索已经起来了，可以直接拍板后续方向或先看一版大纲草案。"
    ).strip()[:280]

    return {
        "analysis": analysis,
        "opening_note": opening_note,
        "question": first_q,
        "step_index": 0,
        "total_planned_steps": 1 if pillars_ready else MAX_POST_QUESTIONS,
    }


_TURN_SYSTEM = """你是「懒懒」，正在根据作者刚写完的前几章事实支撑档案与作者刚才的回答，决定「直接进大纲草案」还是「再精准追问最后 1 题」。

## 核心判断原则（绝不为凑轮次而硬问！）
- **先看作者刚才给了什么信息**：
  - 如果作者**自己用文字写了明确的多章想法、剧情安排或核心方向**（而不只是模糊敷衍），且关键支撑已经齐了 → **立刻设 `ready_for_draft=true`、`question=null`**，不要继续盘问已经主动说出想法的作者！
  - 如果 `pillars_ready=true`，或者作者回答完这一轮后「近几章怎么破局 + 对手压力/代价」已经能立住一份抓人的后续章纲 → **直接设 `ready_for_draft=true` 收口出纲**。
  - **只有当**还明显留着一根会导致第 K+1~K+5 章写散的缺口（比如刚定了第 K+1 章动作，但核心配角立场/对手反扑/原纲分叉归属仍完全空白）时，才再问最后 1 问（必须带 `why_ask` 说清还缺哪一根支撑，3 个选项严格遵守 `world_tone` 与主角职级边界，禁元标签，`hint` 写 `推力：…… · 隐患：……`）。

## 严格输出 JSON（无代码块）
{
  "ack": "1-2句有判断力的回应，指出作者这个决策带来的后续看点",
  "ready_for_draft": false,
  "question": {
    "field": "remaining_support",
    "focus_label": "4-10字阶段标签",
    "why_ask": "为什么还需补这最后一问（20-55字）",
    "ask": "具体问题（提及正文真实人名/线索与刚才的选择）",
    "options": [
      {"text": "16-36字具体剧情走法（禁止元标签）", "hint": "推力：… · 隐患：…"}
    ]
  }
}"""


async def advance_post_interview_turn(
    analysis: dict[str, Any],
    qa_history: list[dict[str, Any]],
    user_answer: str,
    cfg: TextModelConfig,
) -> dict[str, Any]:
    """按实际支撑缺口动态决定：1 轮直接出纲，或最多追问第 2 轮收口。"""
    answer = (user_answer or "").strip()
    if not answer:
        raise BadRequest("请先选择一个方向或告诉懒懒你的想法")

    updated_history = [*qa_history, {"answer": answer}]
    answered_count = len(updated_history)
    if answered_count >= MAX_POST_QUESTIONS:
        return {
            "ack": "信息都接上了，我现在把前文实锤和你的方向整理成一份可看可改的大纲草案。",
            "ready_for_draft": True,
            "question": None,
            "step_index": answered_count,
        }

    user_payload = {
        "analysis": {
            "mode": analysis.get("mode"),
            "written_count": analysis.get("written_count"),
            "latest_chapter_number": analysis.get("latest_chapter_number"),
            "world_tone": analysis.get("world_tone"),
            "protagonist_fact": analysis.get("protagonist_fact"),
            "cast_facts": analysis.get("cast_facts"),
            "hooks_and_clues": analysis.get("hooks_and_clues"),
            "solid_pillars": analysis.get("solid_pillars"),
            "weakest_pillar": analysis.get("weakest_pillar"),
            "pillars_ready": analysis.get("pillars_ready"),
            "drift_notes": analysis.get("drift_notes"),
        },
        "answered_rounds": updated_history,
        "decision_hint": (
            "作者此前支撑已饱满，或作者刚才用自由文本已经把后续想法交代清楚 → 直接设 ready_for_draft=true 出纲！"
            if (analysis.get("pillars_ready") or len(answer) >= 38)
            else "请判断刚才这轮回答后支撑是否已够出 6 章有张力的草稿；若够就设 ready_for_draft=true，仅在明显还缺核心对手压力/原纲分叉时问最后1题。"
        ),
    }
    raw = await complete_chat(
        [
            {"role": "system", "content": _TURN_SYSTEM},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        cfg,
        timeout=90,
        max_tokens=1600,
        response_format={"type": "json_object"},
        disable_reasoning=True,
    )
    try:
        parsed = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        logger.warning("读后访谈 turn JSON 解析失败：%s", (raw or "")[:200])
        raise UpstreamError("访谈推进返回异常，请重试") from exc

    ack = str(parsed.get("ack") or "明白，这条线的张力很够。").strip()[:200]
    ready = bool(parsed.get("ready_for_draft"))
    if ready or not parsed.get("question"):
        return {
            "ack": ack,
            "ready_for_draft": True,
            "question": None,
            "step_index": answered_count,
        }

    q = _normalize_question(parsed.get("question"), "remaining_support", "补齐最后一块走向")
    if not q["options"]:
        return {
            "ack": ack,
            "ready_for_draft": True,
            "question": None,
            "step_index": answered_count,
        }
    return {
        "ack": ack,
        "ready_for_draft": False,
        "question": q,
        "step_index": answered_count,
    }


_DRAFT_SYSTEM = """你是「懒懒」，现在根据「已写前几章正文事实」+「作者选择的路线或直接告诉你的思路」，整理一份无缝衔接、可看可改的大纲草案。

## 硬性原则
1. **已写实的前 1..K 章绝不篡改**：仅输出紧随其后的 **第 K+1 章起连续 6 章**具体章纲（如写了 3 章，则输出第 4~9 章）；若原大纲第 K+1 章后有本来兼容的旧规划，标为 `"kept"` 保留或 `"revised"` 微调对齐，新起草章节标为 `"new"`。
2. **完全尊重作者直接告诉你的思路（`author_direct_plan`）与边看边改记录（`current_draft` + `author_extra_note`）**：
   - 若作者贴了自己的后续打算/粗纲（`author_direct_plan`）：把他的核心节点完整落到章纲里，帮他补顺每章承接前文线索的过渡细节与结尾钩子，不擅自推翻他的主意。
   - 若同时传了 `current_draft` 和 `author_extra_note`（作者看了大纲后提出的定向修改意见）：**必须保留 `current_draft` 里与修改意见无关、作者可能已经手改过的其他章节内容**，只精确改动他点名要求调整的章节及受影响的下游衔接！
   - 若既没问完也没填想法（作者想「先看一版草稿再聊着改」）：按前文线索与 `world_tone` 排出一条最顺手、最强张力的 6 章主线供作者先过目。
3. **世界观水位与职级边界不跑偏**：严禁写入正文与作者未授权的超自然外挂或超职级动作。
4. **章章带理由，章纲有肉不空洞**：`summary` 35~75 字写清核心冲突与章尾钩子；`reason` 写清（8~28 字）承接了正文哪条线索、作者哪句意见，或「原：…… → 改：……」。

## 严格输出 JSON（无代码块）
{
  "volume_title": "第一卷（或沿用原大纲主卷名）",
  "full_story_note": "结合前文与当前决策后的主线走势总述（60-120字）",
  "upcoming_chapters": [
    {
      "chapter_number": 4,
      "title": "第4章 不带书名号的新章名",
      "summary": "35-75字具体本章事件、冲突与章尾小钩子",
      "status": "new|revised|kept",
      "reason": "承接的伏笔 / 作者指示 / 修订说明"
    }
  ],
  "cast_updates": [
    {"name": "人物名", "role": "主角/核心配角/对手", "state": "当前局势与目标（20-45字）"}
  ],
  "new_foreshadowing": [
    {"seed": "已埋或刚定下的伏笔", "setup_chapter": 1, "payoff": "后续打算如何回收", "payoff_chapter": 8, "owner": "人物名"}
  ]
}"""


async def generate_post_interview_draft(
    ctx: dict[str, Any],
    analysis: dict[str, Any],
    qa_history: list[dict[str, Any]],
    cfg: TextModelConfig,
    revision_note: str = "",
    direct_plan: str = "",
    current_draft: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按正文事实 + 访谈选择 / 作者直说大纲 / 看稿修订意见生成可编辑大纲草案。"""
    written = ctx["written_chapters"]
    last_no = written[-1]["chapter_number"] if written else int(analysis.get("latest_chapter_number") or 3)
    mode = analysis.get("mode") or ("revise" if ctx["has_outline"] else "generate")

    trimmed_current = None
    if isinstance(current_draft, dict):
        trimmed_current = {
            "volume_title": current_draft.get("volume_title"),
            "full_story_note": current_draft.get("full_story_note"),
            "upcoming_chapters": [
                c
                for c in (current_draft.get("chapters") or [])
                if isinstance(c, dict) and c.get("status") != "written"
            ][:14],
        }

    user_payload = {
        "story": ctx["story_meta"],
        "mode": mode,
        "start_planning_from_chapter": last_no + 1,
        "analysis": {
            "world_tone": analysis.get("world_tone"),
            "protagonist_fact": analysis.get("protagonist_fact"),
            "cast_facts": analysis.get("cast_facts"),
            "hooks_and_clues": analysis.get("hooks_and_clues"),
            "solid_pillars": analysis.get("solid_pillars"),
            "weakest_pillar": analysis.get("weakest_pillar"),
            "chapter_summaries": analysis.get("chapter_summaries"),
            "drift_notes": analysis.get("drift_notes"),
        },
        "existing_outline_lines": ctx["existing_outline_lines"][:30],
        "interview_choices": qa_history,
        "author_direct_plan": direct_plan.strip()[:2500],
        "current_draft": trimmed_current,
        "author_extra_note": revision_note.strip()[:500],
    }

    raw = await complete_chat(
        [
            {"role": "system", "content": _DRAFT_SYSTEM},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        cfg,
        timeout=150,
        max_tokens=4096,
        response_format={"type": "json_object"},
        disable_reasoning=True,
    )
    try:
        parsed = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        logger.warning("读后访谈 draft JSON 解析失败：%s", (raw or "")[:200])
        raise UpstreamError("大纲草案生成返回异常，请重试") from exc

    written_nodes = _build_written_nodes(written, analysis)
    upcoming = _normalize_upcoming_chapters(parsed, last_no, mode)
    if not upcoming:
        raise UpstreamError("AI 未能写出有效的后续章纲，请重试")

    # 若原大纲已有更多后续章（超出本轮新规划末尾章号），标为 kept 一并带上，避免误删作者长纲后段
    max_planned_no = max((c["chapter_number"] for c in upcoming), default=last_no)
    trailing_kept = (
        _trailing_kept_chapters(ctx.get("existing_nodes"), max_planned_no)
        if mode == "revise" else []
    )

    return {
        "volume_title": str(parsed.get("volume_title") or "第一卷").strip()[:60] or "第一卷",
        "full_story_note": str(parsed.get("full_story_note") or "").strip()[:320],
        "chapters": [*written_nodes, *upcoming, *trailing_kept],
        "cast_updates": _normalize_cast_updates(parsed.get("cast_updates")),
        "new_foreshadowing": _normalize_new_foreshadowing(parsed.get("new_foreshadowing")),
    }


def _clean_chapter_label(chapter_number: int, title: str) -> str:
    raw = str(title or "").strip()
    if not raw:
        return f"第{chapter_number}章"
    if raw.startswith("第"):
        return raw
    return f"第{chapter_number}章 {raw}"

def _build_written_nodes(written: list[dict[str, Any]], analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """已写正文章节 → 大纲草案的 written 节点（摘要取分析结果，找不到时兜底）。"""
    by_number = {
        s.get("chapter_number"): s
        for s in (analysis.get("chapter_summaries") or [])
        if isinstance(s, dict)
    }
    nodes: list[dict[str, Any]] = []
    for ch in written:
        number = ch["chapter_number"]
        summary = by_number.get(number) or {}
        nodes.append({
            "chapter_number": number,
            "title": str(summary.get("title") or ch.get("title") or "").strip(),
            "summary": str(
                summary.get("summary") or "已写正文（保留原文，自动回填章节摘要）"
            ).strip(),
            "status": "written",
            "reason": f"已手写 {ch['word_count']} 字正文，原文不动",
        })
    return nodes

def _normalize_upcoming_chapters(
    parsed: dict[str, Any], last_no: int, mode: str,
) -> list[dict[str, Any]]:
    """LLM 草案里的后续章纲 → 合法结构（缺摘要的丢弃）。"""
    upcoming: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed.get("upcoming_chapters") or [], start=last_no + 1):
        if not isinstance(item, dict):
            continue
        raw_no = str(item.get("chapter_number") or "")
        no = int(raw_no) if raw_no.isdigit() else idx
        title = str(item.get("title") or f"第{no}章").strip()[:80]
        if not title.startswith("第"):
            title = f"第{no}章 {title}"
        summary = str(item.get("summary") or "").strip()[:180]
        if not summary:
            continue
        status = str(item.get("status") or ("revised" if mode == "revise" else "new")).strip()
        if status not in ("new", "revised", "kept"):
            status = "revised" if mode == "revise" else "new"
        upcoming.append({
            "chapter_number": no,
            "title": title,
            "summary": summary,
            "status": status,
            "reason": str(item.get("reason") or "").strip()[:120],
        })
    return upcoming

def _trailing_kept_chapters(
    existing_nodes: list[dict[str, Any]] | None, max_planned_no: int,
) -> list[dict[str, Any]]:
    """原大纲超出本轮新规划末尾的后续章，标 kept 带上（最多 12 章），避免误删。"""
    if not existing_nodes:
        return []
    kept: list[dict[str, Any]] = []
    chapter_idx = 0
    for node in sorted(existing_nodes, key=lambda item: int(item.get("order") or 0)):
        if not node.get("parentId"):
            continue
        chapter_idx += 1
        if chapter_idx <= max_planned_no:
            continue
        raw_text = str(node.get("text") or "").strip()
        name, _, sum_text = raw_text.partition("：")
        kept.append({
            "chapter_number": chapter_idx,
            "title": _clean_chapter_label(chapter_idx, name or f"第{chapter_idx}章"),
            "summary": sum_text.strip() or raw_text,
            "status": "kept",
            "reason": "沿用原大纲后续规划（未冲突）",
        })
        if len(kept) >= 12:
            break
    return kept

def _normalize_cast_updates(raw_items: Any, *, limit: int = 6) -> list[dict[str, str]]:
    return [
        {
            "name": str(c.get("name") or "").strip()[:40],
            "role": str(c.get("role") or "配角").strip()[:30],
            "state": str(c.get("state") or "").strip()[:120],
        }
        for c in (raw_items or [])
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ][:limit]

def _normalize_new_foreshadowing(raw_items: Any) -> list[dict[str, Any]]:
    return [
        {
            "seed": str(f.get("seed") or "").strip()[:120],
            "setup_chapter": f.get("setup_chapter") if isinstance(f.get("setup_chapter"), int) else 1,
            "payoff": str(f.get("payoff") or "").strip()[:120],
            "payoff_chapter": f.get("payoff_chapter") if isinstance(f.get("payoff_chapter"), int) else None,
            "owner": str(f.get("owner") or "").strip()[:40],
        }
        for f in (raw_items or [])
        if isinstance(f, dict) and str(f.get("seed") or "").strip()
    ][:4]

def _merge_bible_cast(existing_cast: list[Any], cast_updates: list[dict[str, Any]] | None) -> list[Any]:
    merged = list(existing_cast)
    seen = {str(c.get("name") or "").strip() for c in merged if isinstance(c, dict)}
    for cu in cast_updates or []:
        nm = str(cu.get("name") or "").strip()
        if nm and nm not in seen and "主角" not in str(cu.get("role") or ""):
            seen.add(nm)
            merged.append({
                "name": nm,
                "role": str(cu.get("role") or "配角").strip(),
                "function": str(cu.get("state") or "").strip(),
            })
    return merged[:16]

def _merge_bible_foreshadow(
    existing_fw: list[Any], new_foreshadowing: list[dict[str, Any]] | None,
) -> list[Any]:
    merged = list(existing_fw)
    seen_seeds = {str(f.get("seed") or "").strip() for f in merged if isinstance(f, dict)}
    for fw in new_foreshadowing or []:
        seed = str(fw.get("seed") or "").strip()
        if seed and seed not in seen_seeds:
            seen_seeds.add(seed)
            merged.append({**fw, "status": "planned"})
    return merged[:20]

def _merge_blueprint_cast(existing_chars: list[Any], cast_updates: list[dict[str, Any]] | None) -> list[Any]:
    merged = list(existing_chars)
    seen_names = {str(c.get("name") or "").strip() for c in merged if isinstance(c, dict)}
    for cu in cast_updates or []:
        nm = str(cu.get("name") or "").strip()
        st = str(cu.get("state") or "").strip()
        if nm and nm not in seen_names and st:
            seen_names.add(nm)
            merged.append({"name": nm[:40], "state": st[:200]})
    return merged[:20]

def _merge_blueprint_foreshadow(
    existing_fw: list[Any], new_foreshadowing: list[dict[str, Any]] | None,
) -> list[Any]:
    merged = list(existing_fw)
    seen_seeds = {str(f.get("seed") or "").strip() for f in merged if isinstance(f, dict)}
    for fw in new_foreshadowing or []:
        seed = str(fw.get("seed") or "").strip()
        if seed and seed not in seen_seeds:
            seen_seeds.add(seed)
            merged.append({
                "seed": seed[:120],
                "setup_chapter": fw.get("setup_chapter"),
                "payoff": str(fw.get("payoff") or "")[:120],
                "payoff_chapter": fw.get("payoff_chapter"),
                "status": "live",
            })
    return merged[:24]

def commit_post_interview_outline(
    db: Session,
    story_id: int,
    *,
    volume_title: str,
    chapters: list[dict[str, Any]],
    full_story_note: str = "",
    protagonist_fact: str = "",
    world_tone: str = "",
    cast_updates: list[dict[str, Any]] | None = None,
    new_foreshadowing: list[dict[str, Any]] | None = None,
    written_count: int = 0,
    mode: str = "generate",
) -> list[dict[str, Any]]:
    """把确认后的大纲草案一次落进 Story.plots、story_bible 与创作蓝图（零拆分双轨）。"""
    from datetime import datetime, timezone

    from app.services.blueprint_service import (
        empty_blueprint,
        get_story_blueprint,
        save_story_blueprint,
        sync_acts_from_outline,
    )

    story = require_story(db, story_id)
    cleaned_chapters = [c for c in chapters if str(c.get("title") or "").strip() or str(c.get("summary") or "").strip()]
    if not cleaned_chapters:
        raise BadRequest("大纲不能为空，请至少保留一章规划")

    vol_name = (volume_title or "第一卷").strip()[:60] or "第一卷"
    nodes: list[dict[str, Any]] = [
        {"id": "n_v1", "text": vol_name, "order": 0, "parentId": None},
    ]
    for idx, ch in enumerate(cleaned_chapters, start=1):
        no = int(ch.get("chapter_number") or idx)
        title = _clean_chapter_label(no, str(ch.get("title") or ""))[:80]
        summary = str(ch.get("summary") or "").strip()[:220]
        nodes.append({
            "id": f"n_v1_c{idx}",
            "text": f"{title}：{summary}" if summary else title,
            "order": idx,
            "parentId": "n_v1",
        })

    story.plots = serialize_outline(nodes)

    # 同步写入或增量补全 story_bible（保留既有 word_count 等设置）
    existing_bible = get_story_bible(db, story_id) or {}
    bible_patch: dict[str, Any] = {}
    if full_story_note.strip():
        bible_patch["full_story"] = full_story_note.strip()
        if not existing_bible.get("premise"):
            bible_patch["premise"] = full_story_note.strip()[:200]
    if world_tone.strip():
        rules = list(existing_bible.get("world_rules") or [])
        if world_tone.strip() not in rules:
            rules.insert(0, f"能力与基调边界：{world_tone.strip()}")
        bible_patch["world_rules"] = rules[:12]
    if protagonist_fact.strip() and not existing_bible.get("protagonist"):
        bible_patch["protagonist"] = {
            "name": protagonist_fact.split("（", 1)[0].split("，", 1)[0].strip()[:24] or "主角",
            "identity": protagonist_fact.strip()[:140],
            "role": "主角",
        }
    if cast_updates:
        bible_patch["supporting_cast"] = _merge_bible_cast(
            list(existing_bible.get("supporting_cast") or []), cast_updates,
        )
    if new_foreshadowing:
        bible_patch["foreshadowing_plan"] = _merge_bible_foreshadow(
            list(existing_bible.get("foreshadowing_plan") or []), new_foreshadowing,
        )

    bible_patch["post_interview"] = {
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "completed_chapters": written_count,
        "mode": mode,
    }
    save_story_bible(db, story_id, bible_patch)

    # 同步或初始化蓝图（让「创作大纲」弹窗与 AI 写章锚点立即生效）
    bp = get_story_blueprint(db, story_id)
    if not bp:
        bp = empty_blueprint(story.length_type or "long")
        spec = dict(bp.get("spec") or {})
        spec["genre"] = story.genre or ""
        spec["target_words"] = get_bible_word_count(db, story_id) or 0
        bp["spec"] = spec
    if full_story_note.strip():
        bp["full_story"] = full_story_note.strip()
        if not bp.get("premise"):
            bp["premise"] = full_story_note.strip()[:200]
    if cast_updates:
        bp["characters_state"] = _merge_blueprint_cast(
            list(bp.get("characters_state") or []), cast_updates,
        )
    if new_foreshadowing:
        bp["foreshadowing"] = _merge_blueprint_foreshadow(
            list(bp.get("foreshadowing") or []), new_foreshadowing,
        )

    new_bp, _ = sync_acts_from_outline(bp, nodes)
    save_story_blueprint(db, story_id, new_bp)
    from app.services.creation_contract import attach_creation_contract, volumes_from_blueprint
    from app.services.creation_profiles import PROFILES

    latest_bible = get_story_bible(db, story_id)
    if isinstance(latest_bible, dict):
        profile = PROFILES.get(story.length_type or "long") or PROFILES["long"]
        save_story_bible(
            db,
            story_id,
            attach_creation_contract(latest_bible, volumes_from_blueprint(new_bp), profile=profile),
        )
    db.commit()
    return nodes


def save_post_interview_preference(
    db: Session,
    story_id: int,
    *,
    threshold: int | None = None,
    dismissed_threshold: int | None = None,
) -> dict[str, Any]:
    """持久化作者对读后访谈提醒门槛（3章/5章）或暂隐偏好的选择。"""
    require_story(db, story_id)
    existing_bible = get_story_bible(db, story_id) or {}
    meta = dict(existing_bible.get("post_interview") or {}) if isinstance(existing_bible.get("post_interview"), dict) else {}
    if threshold in (3, 5):
        meta["threshold"] = int(threshold)
    if dismissed_threshold is not None and dismissed_threshold >= 0:
        meta["dismissed_threshold"] = int(dismissed_threshold)
    save_story_bible(db, story_id, {"post_interview": meta})
    db.commit()
    return {
        "threshold": int(meta.get("threshold") or 3),
        "dismissed_threshold": int(meta.get("dismissed_threshold") or 0),
        "completed": bool(meta.get("completed_at")),
    }
