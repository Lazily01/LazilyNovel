"""
大纲服务。
- 保存/读取大纲（复用 Story.plots 字段）
- 大纲自动生成
"""
from __future__ import annotations

import json
from typing import Any

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.prompts import OUTLINE_GENERATE_PROMPT
from app.services.text_model import TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

logger = get_logger("services.outline_service")

# 大纲节点 schema
OutlineNode = dict[str, Any]  # {"id": "n1", "text": "...", "order": 0, "parentId": "n0" | null}


def parse_outline(raw: str | list | None) -> list[OutlineNode]:
    """将 `plots` 字段的原始值解析为大纲节点列表。

    2026-09 起 plots 为 JSONB/JSON 列（ORM 返回 list）；str 分支保留兼容
    迁移前的旧值与 SQLite 测试环境中的历史字符串。

    注意：plots 历史上被复用过两种语义——
    - 现行：结构化大纲树 [{id, text, order, parentId}]
    - 遗留（手工建书对话框）："情节标签" 字符串数组 ["复仇", "逆袭"]
    后者不是大纲节点，直接交给下游会让 n.get(...) 抛 AttributeError
    （蓝图生成 / 写章上下文都会遍历节点），这里统一过滤为只保留节点对象。
    """
    if raw is None:
        return []
    if isinstance(raw, list):
        return [n for n in raw if isinstance(n, dict)]
    if not isinstance(raw, str):
        return []
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    if isinstance(parsed, list):
        return [n for n in parsed if isinstance(n, dict)]
    return []


def serialize_outline(nodes: list[OutlineNode]) -> list[OutlineNode]:
    """将大纲节点列表整理为可入库的 JSON 值（plots 已是 JSONB/JSON 列，直接存数组）。

    历史签名返回 JSON 字符串；JSONB 迁移后返回 list，调用方 `story.plots = serialize_outline(...)`
    无需改动。仍传给需要字符串的老代码时请自行 json.dumps。
    """
    return nodes


def _build_generate_payload(story_info: str) -> dict:
    """构建大纲自动生成的 LLM 请求 payload。"""
    return {
        "model": "",  # 由调用方填入
        "messages": [
            {"role": "system", "content": OUTLINE_GENERATE_PROMPT},
            {
                "role": "user",
                "content": f"请为以下故事生成大纲：\n{story_info}",
            },
        ],
        "stream": False,
    }


def _parse_generate_json(raw: str) -> list[OutlineNode]:
    """从 LLM 原始输出中提取大纲生成结果。"""
    try:
        nodes = parse_llm_json(raw, expect=list)
    except LLMJSONParseError as exc:
        raise UpstreamError("大纲生成返回的不是有效 JSON 数组") from exc
    return nodes


async def generate_outline(
    story_info: str,
    cfg: TextModelConfig,
) -> list[OutlineNode]:
    """根据故事信息自动生成大纲。"""
    if not story_info.strip():
        raise BadRequest("故事信息为空，无法生成大纲")

    payload = _build_generate_payload(story_info)
    payload["model"] = cfg.model

    raw = await complete_chat(
        payload["messages"],
        cfg,
        timeout=180,
        max_tokens=8192,
    )

    if not raw:
        raise UpstreamError("大纲生成返回空内容，请稍后重试")

    return _parse_generate_json(raw)


# ─── 任意格式大纲 → 结构化（LLM 解析，不用正则猜格式） ────────────

_PARSE_OUTLINE_SYSTEM = """你是长篇小说大纲整理专家。用户会粘贴任意格式的小说大纲：
「第X卷/第X章」列表、缩进层级、编号要点、或自由文字，格式千差万别。

请把它整理成标准 JSON 数组，结构如下：
[
  {"volume": "卷名（原文没有卷概念时全部归入「第一卷」）",
   "chapters": [{"name": "章节名", "summary": "本章概要（一句话；原文没有概要就据该章要点概括）"}]}
]

规则：
1. 严格保持原文的卷章顺序与命名，不要编造原文没有的章节
2. 原文只有卷没有章时，该卷 chapters 为空数组
3. 只输出 JSON 数组本身，不要 markdown 代码块、不要任何解释"""


async def parse_outline_text(raw_text: str, cfg: TextModelConfig) -> list[dict]:
    """把用户粘贴的任意格式大纲解析为 [{volume, chapters:[{name, summary}]}]。"""
    text = (raw_text or "").strip()
    if not text:
        raise BadRequest("大纲文本为空")
    if len(text) > 50_000:
        raise BadRequest("大纲文本过长，请精简后重试")

    raw = await complete_chat(
        [
            {"role": "system", "content": _PARSE_OUTLINE_SYSTEM},
            {"role": "user", "content": text},
        ],
        cfg,
        timeout=180,
        max_tokens=8192,
    )
    if not raw:
        raise UpstreamError("大纲解析返回空内容，请稍后重试")

    try:
        data = parse_llm_json(raw, expect=list)
    except LLMJSONParseError as exc:
        raise UpstreamError("大纲解析返回的不是有效 JSON，请重试") from exc

    if not all(isinstance(v, dict) for v in data):
        raise UpstreamError("大纲解析结果必须是卷章数组")
    return data


def volumes_to_nodes(volumes: list[dict]) -> list[OutlineNode]:
    """卷章结构 → 大纲节点树（卷为父节点、章为子节点）。"""
    nodes: list[OutlineNode] = []
    order = 0
    for vi, vol in enumerate(volumes, 1):
        if not isinstance(vol, dict):
            continue
        title = str(vol.get("volume") or f"第{vi}卷").strip()
        vid = f"n_v{vi}"
        nodes.append({"id": vid, "text": title, "order": order, "parentId": None})
        order += 1
        for ci, ch in enumerate(vol.get("chapters") or [], 1):
            if not isinstance(ch, dict):
                continue
            name = str(ch.get("name") or f"第{ci}章").strip()
            summary = str(ch.get("summary") or "").strip()
            nodes.append({
                "id": f"{vid}_c{ci}",
                "text": f"{name}：{summary}" if summary else name,
                "order": order,
                "parentId": vid,
            })
            order += 1
    return nodes


# ─── 设定材料 → 故事圣经（LLM 结构化） ─────────────────────────

_PARSE_BIBLE_SYSTEM = """你是长篇小说设定整理专家。用户会粘贴任意格式的创作材料：
设定宪章、角色档案、伏笔账本、世界观规则、感情线规划等，格式千差万别。

请把它整理成标准 JSON 对象，结构如下（没有的字段用空值，不要编造）：
{
  "full_story": "完整故事总览：开局、推进、关键转折、代价与结局；不是主题口号",
  "protagonist": {
    "name": "主角名",
    "gender": "男|女（必填，锁定代词防漂移）",
    "personality": "性格",
    "motivation": "动机",
    "starting_state": "开局状态",
    "arc": "成长弧线",
    "fear": "核心恐惧",
    "desire": "内心渴望",
    "inner_conflict": "内部矛盾",
    "pain_point": "痛点经历与底线",
    "drive": "行为驱动",
    "speech": "说话节奏/口头禅",
    "mannerism": "习惯小动作",
    "senses": "固定感知描写"
  },
  "value_tracks": [{"name":"轨道简称，首项为核心卖点","goal":"长期追求，不含结局真相","signals":["能表明变化的具体短语"],"setbacks":["倒退的具体短语"]}],
  "core_conflict": "核心冲突（一句话）",
  "world_rules": ["世界观铁律/能力规则/禁忌，逐条"],
  "supporting_cast": [{
    "name": "角色名",
    "gender": "男|女（必填，锁定代词「他/她」）",
    "role": "身份/与主角关系",
    "function": "剧情功能",
    "desire": "渴望",
    "fear": "恐惧",
    "drive": "行为驱动",
    "speech": "说话方式",
    "mannerism": "标志动作",
    "contempt": "轻蔑台词习惯（反派才填）"
  }],
  "emotion_agents": [{"name": "情绪代理人名", "feedback": "反馈方式", "habit": "口头禅/习惯"}],
  "foreshadowing_plan": [{
    "seed": "伏笔内容",
    "scope": "story|volume|stage",
    "setup_chapter": 埋设章号或null,
    "echo_chapters": [],
    "payoff": "回收方式",
    "payoff_chapter": 回收章号或null,
    "owner": "关联角色名",
    "status": "planned"
  }],
  "style_notes": "文风/称呼/用语规范（如'王桂芬只能称小林，禁止称女婿'）"
}

规则：
1. 忠实于原文，不编造原文没有的设定
2. 规则类内容（禁止/必须/铁律）逐条进 world_rules
3. 人物、伏笔数量按材料实际内容整理，不固定凑数；缺失字段留空
4. 只输出 JSON 对象本身，不要 markdown 代码块、不要任何解释"""


async def parse_bible_text(raw_text: str, cfg: TextModelConfig) -> dict:
    """把任意格式的设定材料整理成故事圣经 JSON。"""
    text = (raw_text or "").strip()
    if not text:
        raise BadRequest("设定材料为空")
    if len(text) > 50_000:
        raise BadRequest("设定材料过长，请精简后重试")

    raw = await complete_chat(
        [
            {"role": "system", "content": _PARSE_BIBLE_SYSTEM},
            {"role": "user", "content": text},
        ],
        cfg,
        timeout=180,
        max_tokens=8192,
    )
    if not raw:
        raise UpstreamError("设定材料整理返回空内容，请稍后重试")

    try:
        data = parse_llm_json(raw, expect=dict)
    except LLMJSONParseError as exc:
        raise UpstreamError("设定材料整理返回的不是有效 JSON，请重试") from exc
    return data
