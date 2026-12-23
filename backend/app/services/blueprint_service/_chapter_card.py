"""单章结构化蓝图卡（含因果与冲突）：提取 / 格式化 / 局部补全 / 乐观锁保存。

所有字段均为可选扩展键，旧蓝图无需迁移；读写兼容 long（篇→卷→章）与 flat（篇→章）。
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.exceptions import Conflict, UpstreamError
from app.services.text_model import EmptyModelResponse, TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

from ._generate import _collect_outline_text
from ._schema import (
    CHAPTER_CARD_FIELDS,
    CHAPTER_CARD_LIST_FIELDS,
    _contract_chapters,
    extract_chapter_card,
    normalize_chapter_card_input,
)
from ._store import get_story_blueprint, save_story_blueprint

logger = get_logger("services.blueprint.chapter_card")

_CARD_SYSTEM = """你是长篇网络小说的策划编辑，负责把单章大纲整理成清晰的「章节设计卡」。

请仅输出一个 JSON 对象，不要 markdown 代码块或额外解释，键名固定为：
{
  "cause":"起因或前文哪个选择导致困境","goal":"当事人诉求","choice":"有代价的选择或解法","cost":"实际代价","effect":"处境变化","complication":"新麻烦",
  "role": "本章定位，如：开局立悬念 / 冲突升级 / 线索推进 / 阶段收束（不超过 16 字）",
  "pov_character": "主视角角色名（单个名字，不知道则留空字符串）",
  "purpose": "本章要完成的叙事作用（1~2 句话）",
  "start_state": "本章开始时主角处境、认知或情绪起点（1 句话）",
  "end_state": "本章结束时发生的状态变化或新处境（1 句话）",
  "key_events": ["2~4 个具体可写的场景推进事件，按先后排列"],
  "must_avoid": ["1~4 条写本章时禁止提前泄露或越界的内容，如后续章节才揭晓的真相/重复前文已完成事件"],
  "suspense_hook": "章末悬念或自然收束点（1 句话）"
}

原则：
1. 严格立足给出的卷章规划、角色设定与前文信息，不凭空捏造后续剧情；
2. 若提供了「后续章节预告」，只用来填写 must_avoid 防止提前剧透，不要把后章事件提前塞进本章 key_events；
3. key_events 尽量围绕 1~2 个核心物件/动作线索贯通全章，不要临时塞入功能重复的新道具；
4. must_avoid 除后章剧透外，还须写明本章禁止提前交代的人物身世/旧伤背景或禁写范围；
5. 表述朴素 concrete，写给写手看，不写“强化张力”“铺陈情绪”这类空话。"""


def has_chapter_card(chapter: dict | None) -> bool:
    card = extract_chapter_card(chapter)
    return any(bool(card[key]) for key in CHAPTER_CARD_FIELDS)


def format_chapter_card_for_prompt(chapter: dict | None) -> str:
    """将单章设计卡格式化为简明中文块（跳过空字段）。"""
    card = extract_chapter_card(chapter)
    lines: list[str] = []
    if card["role"]:
        lines.append(f"- 本章定位：{card['role']}")
    if card["pov_character"]:
        lines.append(f"- 主视角：{card['pov_character']}")
    if card["purpose"]:
        lines.append(f"- 核心作用：{card['purpose']}")
    if card["start_state"] or card["end_state"]:
        start = card["start_state"] or "（接前文）"
        end = card["end_state"] or "（待落点）"
        lines.append(f"- 状态变化：{start} → {end}")
    for key, label in (("cause", "前因"), ("goal", "诉求"), ("choice", "选择"), ("cost", "代价"), ("effect", "后果"), ("complication", "新麻烦")):
        if card[key]:
            lines.append(f"- {label}：{card[key]}")
    if card["key_events"]:
        lines.append("- 关键事件：" + "；".join(card["key_events"]))
    if card["must_avoid"]:
        lines.append("- 本章避让（防剧透/防重复）：" + "；".join(card["must_avoid"]))
    if card["suspense_hook"]:
        lines.append(f"- 结尾悬念/落点：{card['suspense_hook']}")
    return "\n".join(lines)


def _find_chapter_node(bp: dict, chapter: int, length_type: str) -> tuple[dict | None, dict | None, list[dict]]:
    """返回 (所在 act, 目标 chapter 节点, 扁平章节点列表)。"""
    all_nodes: list[dict] = []
    target_act: dict | None = None
    target_node: dict | None = None
    for act in bp.get("acts") or []:
        if not isinstance(act, dict):
            continue
        chs = _contract_chapters(act, length_type)
        for node in chs:
            if not isinstance(node, dict):
                continue
            all_nodes.append(node)
            if node.get("number") == chapter and target_node is None:
                target_act = act
                target_node = node
    all_nodes.sort(key=lambda item: int(item.get("number") or 0))
    return target_act, target_node, all_nodes


def _apply_card_to_node(node: dict, patch: dict, *, fill_missing_only: bool) -> list[str]:
    """原地写入章节点并返回本次实际更新的字段名列表。"""
    updated: list[str] = []
    for key, val in patch.items():
        if key not in CHAPTER_CARD_FIELDS:
            continue
        existing = node.get(key)
        is_empty = (not existing) if key in CHAPTER_CARD_LIST_FIELDS else (not str(existing or "").strip())
        if fill_missing_only and not is_empty:
            continue
        if fill_missing_only and not val:
            continue
        node[key] = val
        updated.append(key)
    return updated


def save_chapter_card(
    db: Session,
    story_id: int,
    chapter: int,
    card: dict,
    *,
    base_version: int | None = None,
) -> tuple[int | None, dict | None]:
    """按乐观锁保存作者编辑的单章结构化设计卡，返回 (new_version, normalized_card)。"""
    bp = get_story_blueprint(db, story_id)
    if not bp:
        return None, None
    current_version = int(bp.get("version") or 0)
    if base_version is not None and base_version != current_version:
        raise Conflict(
            "蓝图已在别处被更新，本次卡片改动未覆盖",
            detail={"current_version": current_version},
        )
    length_type = bp.get("length_type") or "long"
    _, node, _ = _find_chapter_node(bp, chapter, length_type)
    if node is None:
        return None, None
    cleaned = normalize_chapter_card_input(card)
    _apply_card_to_node(node, cleaned, fill_missing_only=False)
    new_version = save_story_blueprint(db, story_id, bp, base_version=current_version)
    return new_version, extract_chapter_card(node)


async def generate_chapter_card(
    db: Session,
    story_id: int,
    chapter: int,
    cfg: TextModelConfig,
    *,
    length_type: str = "long",
    fill_missing_only: bool = True,
) -> dict | None:
    """用 LLM 生成或补全单章 8 字段设计卡并写回蓝图。

    默认 fill_missing_only=True，避免覆盖作者已经手写好的定位/约束。
    """
    bp = get_story_blueprint(db, story_id)
    if not bp:
        return None
    length_type = bp.get("length_type") or length_type
    current_version = int(bp.get("version") or 0)
    act, node, all_nodes = _find_chapter_node(bp, chapter, length_type)
    if node is None:
        return None

    existing_card = extract_chapter_card(node)
    if fill_missing_only and all(bool(existing_card[key]) for key in CHAPTER_CARD_FIELDS):
        return {
            "chapter": chapter,
            "card": existing_card,
            "version": current_version,
            "filled_fields": [],
        }

    prev_nodes = [
        {"number": n.get("number"), "name": n.get("name"), "summary": n.get("summary") or n.get("story") or ""}
        for n in all_nodes
        if int(n.get("number") or 0) == chapter - 1
    ]
    next_nodes = [
        {
            "number": n.get("number"),
            "name": n.get("name"),
            "summary": n.get("summary") or n.get("purpose") or n.get("story") or "",
        }
        for n in all_nodes
        if chapter < int(n.get("number") or 0) <= chapter + 3
    ]
    characters = [
        {
            "name": c.get("name"),
            "role": c.get("role") or c.get("role_type") or "",
            "state": c.get("state") or "",
        }
        for c in (bp.get("characters_state") or [])
        if isinstance(c, dict) and c.get("name")
    ][:10]

    from app.services.blueprint_state_guard import latest_character_states_for_blueprint
    from app.services.text_model import reasoning_extra_for_effort, reasoning_headroom, resolve_reasoning_effort

    characters = latest_character_states_for_blueprint(db, story_id, chapter, characters)

    payload = {
        "chapter": chapter,
        "title": node.get("name") or f"第{chapter}章",
        "summary": node.get("summary") or "",
        "story": node.get("story") or "",
        "existing_card": existing_card,
        "act": {
            "name": (act or {}).get("name") or "",
            "theme": (act or {}).get("theme") or (act or {}).get("line") or "",
            "opponents": (act or {}).get("opponents") or "",
            "cost": (act or {}).get("cost") or "",
            "climax": (act or {}).get("climax") or "",
        },
        "previous_chapter": prev_nodes,
        "upcoming_chapters_spoiler_guard": next_nodes,
        "characters": characters,
        "rules": (bp.get("rules") or [])[:8],
        "outline_excerpt": _collect_outline_text(story_id, db)[:2400],
    }

    eff = resolve_reasoning_effort(cfg, getattr(cfg, "reasoning_effort", None) or "low")
    extra = reasoning_extra_for_effort(cfg, eff)
    card_max = 1600 + reasoning_headroom(eff)
    try:
        raw = await complete_chat(
            [
                {"role": "system", "content": _CARD_SYSTEM},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)[:10_000]},
            ],
            cfg,
            timeout=90,
            max_tokens=card_max,
            extra_body=extra,
            disable_reasoning=(eff == "off"),
        )
    except EmptyModelResponse as exc:
        raise UpstreamError("章设计卡生成返回空内容，请重试") from exc

    try:
        parsed = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        logger.warning("章设计卡 JSON 解析失败 story=%s ch=%s: %s", story_id, chapter, exc)
        raise UpstreamError("章设计卡生成格式异常，请重试") from exc

    cleaned = normalize_chapter_card_input(parsed)
    filled = _apply_card_to_node(node, cleaned, fill_missing_only=fill_missing_only)
    if filled:
        current_version = save_story_blueprint(db, story_id, bp, base_version=current_version)
    return {
        "chapter": chapter,
        "card": extract_chapter_card(node),
        "version": current_version,
        "filled_fields": filled,
    }
