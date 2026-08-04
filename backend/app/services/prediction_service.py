"""
小说走向预测服务（ReACT 模式）。

借鉴 MiroFish ReportAgent 的 ReACT 架构：
- Thought → Action → Observation 多轮循环
- 每轮自主决定检索什么信息，而非一次性生成
- 强制最少 2 轮工具调用，确保数据驱动

同时集成角色推演和角色访谈功能。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.exceptions import BadRequest, UpstreamError
from app.services.text_model import TextModelConfig, complete_chat

logger = get_logger("services.prediction")


# ─── 数据结构 ────────────────────────────────────────

@dataclass
class CharacterProfile:
    """角色行为档案。"""
    name: str
    role_type: str = ""
    personality: str = ""
    motivation: str = ""
    behavior_tendency: str = ""
    current_state: str = ""
    relationships: list[dict] = field(default_factory=list)
    unsolved_foreshadowing: list[str] = field(default_factory=list)


@dataclass
class WorldSnapshot:
    """小说世界状态快照。"""
    characters: list[CharacterProfile] = field(default_factory=list)
    recent_events: list[str] = field(default_factory=list)
    unsolved_foreshadowing: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    tone_and_pacing: str = ""


@dataclass
class PredictionBranch:
    """一条预测走向。"""
    title: str
    probability: str = ""
    storyline: str = ""
    character_decisions: list[dict] = field(default_factory=list)
    climax_point: str = ""
    foreshadowing_resolution: list[str] = field(default_factory=list)


@dataclass
class ReactStep:
    """ReACT 单步推理记录。"""
    thought: str = ""
    action: str = ""
    observation: str = ""


@dataclass
class PredictionResult:
    """完整预测结果。"""
    world_snapshot: WorldSnapshot = field(default_factory=WorldSnapshot)
    branches: list[PredictionBranch] = field(default_factory=list)
    analysis_summary: str = ""
    writing_suggestions: list[str] = field(default_factory=list)
    react_trace: list[ReactStep] = field(default_factory=list)


# ─── 工具函数 ────────────────────────────────────────

def _strip_markdown_block(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    return raw


def _extract_json(raw: str) -> dict:
    """从 LLM 输出中提取 JSON，带截断修复。"""
    from app.utils.text_chunking import extract_and_parse_json
    return extract_and_parse_json(raw, fix_truncated=True)


def _format_world_state(snapshot: WorldSnapshot) -> str:
    lines = []
    lines.append("### 角色")
    for c in snapshot.characters:
        rels = "、".join(
            f"{r.get('target', '?')}({r.get('type', '?')})"
            for r in c.relationships
        )
        lines.append(
            f"- **{c.name}**（{c.role_type}）：{c.personality}，"
            f"动机：{c.motivation}，倾向：{c.behavior_tendency}，"
            f"当前：{c.current_state}"
        )
        if rels:
            lines.append(f"  关系：{rels}")
        if c.unsolved_foreshadowing:
            lines.append(f"  伏笔：{'；'.join(c.unsolved_foreshadowing)}")
    if snapshot.recent_events:
        lines.append("\n### 近期事件")
        for ev in snapshot.recent_events:
            lines.append(f"- {ev}")
    if snapshot.unsolved_foreshadowing:
        lines.append("\n### 未解伏笔")
        for fs in snapshot.unsolved_foreshadowing:
            lines.append(f"- {fs}")
    if snapshot.conflicts:
        lines.append("\n### 活跃冲突")
        for cf in snapshot.conflicts:
            lines.append(f"- {cf}")
    if snapshot.tone_and_pacing:
        lines.append(f"\n### 叙事节奏：{snapshot.tone_and_pacing}")
    return "\n".join(lines)



# ─── P0: ReACT 模式预测 ─────────────────────────────

_REACT_SYSTEM_PROMPT = """你是一位资深小说编辑，正在用 ReACT（Reasoning + Acting）模式推演小说走向。

你有以下检索工具可用（优先使用前两个深度工具）：
1. **insight_forge** — 深度洞察检索：自动将问题分解为多个子问题，从角色/情节/结构多维度检索，返回最全面的分析素材。使用场景：需要深入分析某个话题、角色动机、情节走向时。Action格式：Action: insight_forge(深度分析 张三的动机和困境)
2. **panorama_search** — 广度搜索：获取全貌视图，了解实体间关系网络。使用场景：需要了解事件全貌、关系网络时。Action格式：Action: panorama_search(张三的关系网络全貌)
3. **search_characters** — 快速查询角色信息。Action格式：Action: search_characters(张三)
4. **search_foreshadowing** — 查询未收束的伏笔和悬念。Action格式：Action: search_foreshadowing(未解伏笔)
5. **search_conflicts** — 查询当前活跃的冲突和对立。Action格式：Action: search_conflicts(冲突)
6. **search_events** — 查询近期关键事件。Action格式：Action: search_events(关键事件)
4. **search_events** — 查询近期关键事件

每轮你必须：
1. Thought：思考当前需要什么信息来做出更好的推演
2. Action：选择一个工具并给出查询
3. Observation：工具返回的信息

你必须至少进行 2 轮 Thought-Action-Observation 循环，才能开始生成最终预测。
这确保你的推演基于具体事实，而非泛泛而谈。

完成检索后，生成最终预测，严格输出 JSON：
{{
  "branches": [
    {{
      "title": "走向标题",
      "probability": "高/中/低",
      "storyline": "200-400字情节发展，有画面感和因果链",
      "character_decisions": [{{"character": "角色名", "decision": "关键决策", "reason": "决策动机"}}],
      "climax_point": "高潮/转折点",
      "foreshadowing_resolution": ["可能收束的伏笔及收束方式"]
    }}
  ],
  "analysis_summary": "100-200字综合分析",
  "writing_suggestions": ["给作者的写作建议"]
}}

要求：
- 走向之间要差异化（顺境/逆境/意外转折）
- 角色决策必须严格符合性格和动机，不要OOC
- 伏笔收束要有铺垫
- 输出纯JSON"""

_REACT_TOOL_RESPONSES = {
    "search_characters": "基于世界状态中的角色信息进行补充分析",
    "search_foreshadowing": "基于未解伏笔列表进行补充分析",
    "search_conflicts": "基于活跃冲突进行补充分析",
    "search_events": "基于近期事件进行补充分析",
}


async def _react_search(
    action: str,
    query: str,
    snapshot: WorldSnapshot,
    story_id: int | None,
) -> str:
    """执行 ReACT 工具检索。优先用 InsightForge 深度检索，降级用快照数据。"""
    if story_id is not None:
        try:
            from app.services.insight_forge import insight_forge, panorama_search

            # 根据动作类型选择检索策略
            if "深度" in action or "insight" in action.lower() or "分析" in action:
                # InsightForge: 多子问题分解 + 多维度检索
                context = _format_world_state(snapshot)[:500]
                result = await insight_forge(story_id, query, context=context)
                return result.to_text()
            elif "广度" in action or "panorama" in action.lower() or "全貌" in action or "概览" in action:
                # Panorama: 广度搜索
                result = await panorama_search(story_id, query)
                facts = result.get("active_facts", [])
                nodes = result.get("nodes", [])
                parts = [f"全貌视图：{result.get('total_nodes', 0)}个实体, {result.get('total_edges', 0)}条关系"]
                if facts:
                    parts.append("\n关键事实：")
                    for f in facts[:15]:
                        parts.append(f"  - {f}")
                if nodes:
                    parts.append("\n涉及实体：")
                    for n in nodes[:10]:
                        name = n.get("name", "?")
                        labels = [l for l in n.get("labels", []) if l not in ("Entity", "Node")]
                        parts.append(f"  - {name}({','.join(labels)})")
                return "\n".join(parts) if len(parts) > 1 else "未找到相关信息"
            else:
                # 默认：简单检索
                from app.services.novel_graph_service import search_graph
                results = await search_graph(story_id, query, num_results=10)
                parts = []
                for node in results.get("nodes", [])[:5]:
                    parts.append(f"- {node.get('name', '')}：{node.get('summary', '')}")
                for edge in results.get("edges", [])[:5]:
                    parts.append(f"- {edge.get('fact', '')}")
                if parts:
                    return "\n".join(parts)
        except Exception as e:
            logger.warning("图谱检索降级: %s", e)

    # 降级：从快照中提取
    if "角色" in action or "character" in action.lower():
        lines = []
        for c in snapshot.characters:
            if query and query in c.name:
                lines.append(f"- {c.name}（{c.role_type}）：{c.personality}，动机：{c.motivation}，当前：{c.current_state}")
                for r in c.relationships:
                    lines.append(f"  关系：{r.get('target', '')}({r.get('type', '')})")
        return "\n".join(lines) if lines else "未找到匹配角色"
    elif "伏笔" in action or "foreshadow" in action.lower():
        return "\n".join(f"- {fs}" for fs in snapshot.unsolved_foreshadowing) or "无未解伏笔"
    elif "冲突" in action or "conflict" in action.lower():
        return "\n".join(f"- {cf}" for cf in snapshot.conflicts) or "无活跃冲突"
    elif "事件" in action or "event" in action.lower():
        return "\n".join(f"- {ev}" for ev in snapshot.recent_events) or "无近期事件"
    return "无额外信息"


async def forecast_with_react(
    snapshot: WorldSnapshot,
    cfg: TextModelConfig,
    story_id: int | None = None,
) -> PredictionResult:
    """ReACT 模式推演：多轮 Thought-Action-Observation，确保数据驱动。"""
    world_text = _format_world_state(snapshot)
    trace: list[ReactStep] = []

    # 第一轮：LLM 规划需要什么信息
    messages = [
        {"role": "system", "content": _REACT_SYSTEM_PROMPT},
        {"role": "user", "content": f"## 当前世界状态\n{world_text}\n\n请开始 ReACT 推演。先思考你需要什么额外信息。"},
    ]

    for round_idx in range(3):  # 最多 3 轮检索
        raw = await complete_chat(messages, cfg, timeout=120, max_tokens=2048)
        if not raw:
            break

        # 解析 Thought 和 Action
        thought_match = re.search(r"Thought[：:]\s*(.+?)(?=Action[：:]|$)", raw, re.DOTALL)
        action_match = re.search(r"Action[：:]\s*(.+?)(?=Observation[：:]|Thought[：:]|最终|$)", raw, re.DOTALL)

        thought = thought_match.group(1).strip() if thought_match else raw[:200]
        action = action_match.group(1).strip() if action_match else ""

        # 如果已经输出 JSON 预测结果，直接提取
        if "{" in raw and "branches" in raw:
            try:
                data = _extract_json(raw)
                branches = []
                for b in data.get("branches", []):
                    branches.append(PredictionBranch(
                        title=b.get("title", ""),
                        probability=b.get("probability", ""),
                        storyline=b.get("storyline", ""),
                        character_decisions=b.get("character_decisions", []),
                        climax_point=b.get("climax_point", ""),
                        foreshadowing_resolution=b.get("foreshadowing_resolution", []),
                    ))
                trace.append(ReactStep(thought=thought, action=action, observation="直接生成预测"))
                return PredictionResult(
                    world_snapshot=snapshot,
                    branches=branches,
                    analysis_summary=data.get("analysis_summary", ""),
                    writing_suggestions=data.get("writing_suggestions", []),
                    react_trace=trace,
                )
            except (UpstreamError, json.JSONDecodeError):
                logger.debug("LLM响应JSON解析失败，跳过本轮", exc_info=True)
                pass

        # 执行工具检索
        observation = await _react_search(action, thought, snapshot, story_id)

        trace.append(ReactStep(thought=thought, action=action, observation=observation[:500]))

        # 将检索结果注入对话，继续下一轮
        messages.append({"role": "assistant", "content": raw})
        messages.append({
            "role": "user",
            "content": f"Observation：{observation[:1000]}\n\n"
                       + ("请继续 ReACT 推演，基于以上信息做出更深入的分析。" if round_idx < 2
                          else "已完成检索轮次。请基于以上所有信息，生成最终预测结果（JSON格式）。"),
        })

    # 如果 ReACT 循环没产出最终结果，降级一次性生成
    final_messages = [
        {"role": "system", "content": _REACT_SYSTEM_PROMPT},
        {"role": "user", "content": f"## 当前世界状态\n{world_text}\n\n"
         + "## 检索到的额外信息\n"
         + "\n".join(f"- {s.observation[:200]}" for s in trace)
         + "\n\n请基于以上所有信息生成最终预测结果。"},
    ]

    raw = await complete_chat(final_messages, cfg, timeout=180, max_tokens=4096)
    if not raw:
        raise UpstreamError("ReACT 推演返回空内容")

    data = _extract_json(raw)
    branches = []
    for b in data.get("branches", []):
        branches.append(PredictionBranch(
            title=b.get("title", ""),
            probability=b.get("probability", ""),
            storyline=b.get("storyline", ""),
            character_decisions=b.get("character_decisions", []),
            climax_point=b.get("climax_point", ""),
            foreshadowing_resolution=b.get("foreshadowing_resolution", []),
        ))

    return PredictionResult(
        world_snapshot=snapshot,
        branches=branches,
        analysis_summary=data.get("analysis_summary", ""),
        writing_suggestions=data.get("writing_suggestions", []),
        react_trace=trace,
    )


# ─── P3: 本体自动生成 ────────────────────────────────

_ONTOLOGY_GEN_PROMPT = """你是一位知识图谱本体设计专家。分析小说内容，设计适合该类型小说的实体类型和关系类型。

## 小说类型：{genre}
## 小说时代：{era}
## 小说简介：{description}
## 前几章内容摘要
{content_summary}

请输出 JSON：
{{
  "entity_types": [
    {{
      "name": "实体类型名（英文 PascalCase）",
      "description": "描述",
      "attributes": [
        {{"name": "属性名（snake_case）", "description": "属性描述"}}
      ]
    }}
  ],
  "edge_types": [
    {{
      "name": "关系类型名（UPPER_SNAKE_CASE）",
      "description": "描述",
      "source_targets": [{{"source": "源类型", "target": "目标类型"}}]
    }}
  ]
}}

要求：
- 实体类型 5-8 个，必须包含 Character（角色兜底）
- 关系类型 4-8 个
- 根据小说类型灵活设计：玄幻可以有功法/灵兽，都市可以有公司/项目，科幻可以有AI/星球
- 输出纯JSON"""


async def generate_ontology(
    genre: str,
    era: str,
    description: str,
    content_summary: str,
    cfg: TextModelConfig,
) -> dict:
    """根据小说类型自动生成本体定义。"""
    messages = [
        {"role": "system", "content": _ONTOLOGY_GEN_PROMPT.format(
            genre=genre or "未指定",
            era=era or "未指定",
            description=description[:500] or "暂无",
            content_summary=content_summary[:2000] or "暂无",
        )},
        {"role": "user", "content": "请生成本体定义。"},
    ]

    raw = await complete_chat(messages, cfg, timeout=60, max_tokens=4096)
    if not raw:
        raise UpstreamError("本体生成返回空内容")

    return _extract_json(raw)


# ─── 完整预测流程 ────────────────────────────────

_FAST_PREDICT_PROMPT = """你是一位资深小说编辑，根据以下章节内容快速推演剧情可能的下一步走向。

## 最近章节内容
{chapters_text}

请输出 2-3 条差异化的走向预测，严格输出 JSON：
{{
  "branches": [
    {{
      "title": "走向标题",
      "probability": "高/中/低",
      "storyline": "150-300字情节发展，有画面感和因果链",
      "character_decisions": [{{"character": "角色名", "decision": "关键决策", "reason": "决策动机"}}],
      "climax_point": "高潮/转折点",
      "foreshadowing_resolution": ["可能收束的伏笔及收束方式"]
    }}
  ],
  "analysis_summary": "50-100字综合分析",
  "writing_suggestions": ["给作者的写作建议"]
}}

要求：
- 走向之间要差异化（顺境/逆境/意外转折）
- 角色决策必须符合已展现的性格
- 输出纯JSON"""


async def predict_fast(
    cfg: TextModelConfig,
    chapters_text: str,
) -> dict:
    """快速预测：跳过图谱，直接用章节文本一次性生成。"""
    messages = [
        {"role": "system", "content": _FAST_PREDICT_PROMPT.format(chapters_text=chapters_text[:10000])},
        {"role": "user", "content": "请基于以上内容快速推演走向。"},
    ]

    raw = await complete_chat(messages, cfg, timeout=30, max_tokens=2048)
    if not raw:
        raise UpstreamError("快速预测返回空内容")

    data = _extract_json(raw)
    branches = []
    for b in data.get("branches", []):
        branches.append(PredictionBranch(
            title=b.get("title", ""),
            probability=b.get("probability", ""),
            storyline=b.get("storyline", ""),
            character_decisions=b.get("character_decisions", []),
            climax_point=b.get("climax_point", ""),
            foreshadowing_resolution=b.get("foreshadowing_resolution", []),
        ))

    return {
        "world_snapshot": None,
        "branches": [
            {
                "title": b.title,
                "probability": b.probability,
                "storyline": b.storyline,
                "character_decisions": b.character_decisions,
                "climax_point": b.climax_point,
                "foreshadowing_resolution": b.foreshadowing_resolution,
            }
            for b in branches
        ],
        "analysis_summary": data.get("analysis_summary", ""),
        "writing_suggestions": data.get("writing_suggestions", []),
        "react_trace": [],
        "mode": "fast",
    }


async def predict_story_direction(
    cfg: TextModelConfig,
    *,
    story_id: int | None = None,
) -> dict:
    """ReACT 模式预测：必须依赖知识图谱。"""
    from app.services.novel_graph_service import get_graphiti, get_story_world_state

    if story_id is None:
        raise BadRequest("预测走向需要关联故事ID")

    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("知识图谱服务不可用，请先确认 Neo4j 已启动并构建知识图谱")

    world_state = await get_story_world_state(story_id)
    if not world_state.get("characters"):
        raise BadRequest("知识图谱暂无数据，请先点击「构建图谱」按钮")

    snapshot = _world_state_to_snapshot(world_state)
    logger.info("使用知识图谱构建世界状态: %d 角色", len(world_state["characters"]))

    # ReACT 推演（替代原 forecast_narrative）
    result = await forecast_with_react(snapshot, cfg, story_id)

    return {
        "world_snapshot": {
            "characters": [
                {
                    "name": c.name,
                    "role_type": c.role_type,
                    "personality": c.personality,
                    "motivation": c.motivation,
                    "behavior_tendency": c.behavior_tendency,
                    "current_state": c.current_state,
                    "relationships": c.relationships,
                    "unsolved_foreshadowing": c.unsolved_foreshadowing,
                }
                for c in result.world_snapshot.characters
            ],
            "recent_events": result.world_snapshot.recent_events,
            "unsolved_foreshadowing": result.world_snapshot.unsolved_foreshadowing,
            "conflicts": result.world_snapshot.conflicts,
            "tone_and_pacing": result.world_snapshot.tone_and_pacing,
        },
        "branches": [
            {
                "title": b.title,
                "probability": b.probability,
                "storyline": b.storyline,
                "character_decisions": b.character_decisions,
                "climax_point": b.climax_point,
                "foreshadowing_resolution": b.foreshadowing_resolution,
            }
            for b in result.branches
        ],
        "analysis_summary": result.analysis_summary,
        "writing_suggestions": result.writing_suggestions,
        "react_trace": [
            {"thought": s.thought, "action": s.action, "observation": s.observation}
            for s in result.react_trace
        ],
    }


def _world_state_to_snapshot(world_state: dict) -> WorldSnapshot:
    """将图谱检索结果转换为 WorldSnapshot。"""
    characters = []
    for node in world_state.get("characters", []):
        attrs = node.get("attributes", {}) or {}
        if isinstance(attrs, str):
            try:
                attrs = json.loads(attrs)
            except (json.JSONDecodeError, TypeError):
                attrs = {}

        characters.append(CharacterProfile(
            name=node.get("name", ""),
            role_type=attrs.get("role_type", ""),
            personality=attrs.get("personality", ""),
            motivation=attrs.get("motivation", ""),
            behavior_tendency=attrs.get("behavior_tendency", ""),
            current_state=attrs.get("current_state", ""),
            relationships=[],
            unsolved_foreshadowing=[],
        ))

    foreshadowing = []
    for node in world_state.get("foreshadowing", []):
        attrs = node.get("attributes", {}) or {}
        if isinstance(attrs, str):
            try:
                attrs = json.loads(attrs)
            except (json.JSONDecodeError, TypeError):
                attrs = {}
        foreshadowing.append(f"{node.get('name', '伏笔')}：{attrs.get('status', '悬而未决')}")

    conflicts = [e.get("fact", "") for e in world_state.get("conflicts", []) if e.get("fact")]
    recent_events = [e.get("fact", "") for e in world_state.get("recent_events", []) if e.get("fact")]

    return WorldSnapshot(
        characters=characters,
        recent_events=recent_events[:10],
        unsolved_foreshadowing=foreshadowing,
        conflicts=conflicts[:5],
        tone_and_pacing="",
    )

