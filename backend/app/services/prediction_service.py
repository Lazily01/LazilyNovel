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
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from pydantic_ai import RunContext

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
# 基于 pydantic-ai V2 的原生 function calling（替代旧文本协议 ReACT）。


class PredictionOutput(BaseModel):
    """ReACT 预测的结构化输出（pydantic-ai result_type）。"""

    branches: list[dict] = Field(default_factory=list)
    analysis_summary: str = ""
    writing_suggestions: list[str] = Field(default_factory=list)


@dataclass
class _AgentDeps:
    """工具运行时的依赖：世界快照 + 图谱 story_id。"""

    snapshot: WorldSnapshot
    story_id: int | None


async def _tool_insight_forge(ctx: RunContext[_AgentDeps], query: str) -> str:
    """深度洞察检索：把问题分解为多个子问题，从角色/情节/结构多维度检索。

    使用场景：需要深入分析某个话题、角色动机、情节走向时。
    """
    if ctx.deps.story_id is None:
        return "（未关联故事，跳过深度检索）"
    try:
        from app.services.insight_forge import insight_forge
        context = _format_world_state(ctx.deps.snapshot)[:500]
        result = await insight_forge(ctx.deps.story_id, query, context=context)
        return result.to_text()[:1500]
    except Exception as exc:
        logger.warning("insight_forge 检索失败: %s", exc)
        return "（深度检索失败）"


async def _tool_panorama_search(ctx: RunContext[_AgentDeps], query: str) -> str:
    """广度搜索：获取实体间关系网络的全貌视图。

    使用场景：需要了解事件全貌、关系网络时。
    """
    if ctx.deps.story_id is None:
        return "（未关联故事，跳过广度搜索）"
    try:
        from app.services.insight_forge import panorama_search
        result = await panorama_search(ctx.deps.story_id, query)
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
        return "\n".join(parts)[:1500] if len(parts) > 1 else "未找到相关信息"
    except Exception as exc:
        logger.warning("panorama_search 检索失败: %s", exc)
        return "（广度搜索失败）"


async def _tool_search_characters(ctx: RunContext[_AgentDeps], name: str = "") -> str:
    """快速查询角色信息（性格/动机/当前状态/关系）。"""
    snapshot = ctx.deps.snapshot
    lines = []
    for c in snapshot.characters:
        if not name or name in c.name:
            lines.append(f"- {c.name}（{c.role_type}）：{c.personality}，动机：{c.motivation}，当前：{c.current_state}")
            for r in c.relationships:
                lines.append(f"  关系：{r.get('target', '')}({r.get('type', '')})")
    return "\n".join(lines)[:1500] if lines else "未找到匹配角色"


async def _tool_search_foreshadowing(ctx: RunContext[_AgentDeps]) -> str:
    """查询未收束的伏笔和悬念。"""
    snapshot = ctx.deps.snapshot
    return "\n".join(f"- {fs}" for fs in snapshot.unsolved_foreshadowing) or "无未解伏笔"


async def _tool_search_conflicts(ctx: RunContext[_AgentDeps]) -> str:
    """查询当前活跃的冲突和对立。"""
    snapshot = ctx.deps.snapshot
    return "\n".join(f"- {cf}" for cf in snapshot.conflicts) or "无活跃冲突"


async def _tool_search_events(ctx: RunContext[_AgentDeps]) -> str:
    """查询近期关键事件。"""
    snapshot = ctx.deps.snapshot
    return "\n".join(f"- {ev}" for ev in snapshot.recent_events) or "无近期事件"


async def forecast_with_react(
    snapshot: WorldSnapshot,
    cfg: TextModelConfig,
    story_id: int | None = None,
) -> PredictionResult:
    """ReACT 模式推演：pydantic-ai 原生工具循环（Thought-Action-Observation 由框架驱动）。"""
    from app.services.agent_base import create_agent, run_agent

    world_text = _format_world_state(snapshot)
    deps = _AgentDeps(snapshot=snapshot, story_id=story_id)

    agent = create_agent(
        cfg,
        instructions=(
            "你是一位资深小说编辑，正在用 ReACT 模式推演小说走向。\n"
            "先用检索工具获取事实（角色/伏笔/冲突/事件/深度洞察），"
            "至少调用 2 次工具后再生成最终预测。\n"
            "预测要求：走向之间差异化（顺境/逆境/意外转折）；"
            "角色决策严格符合性格和动机，不要 OOC；伏笔收束要有铺垫。"
        ),
        output_type=PredictionOutput,
        tools=[
            _tool_insight_forge,
            _tool_panorama_search,
            _tool_search_characters,
            _tool_search_foreshadowing,
            _tool_search_conflicts,
            _tool_search_events,
        ],
        deps_type=_AgentDeps,
    )

    result = await run_agent(
        agent,
        f"## 当前世界状态\n{world_text}\n\n请开始推演：先检索你需要的额外信息，再生成最终预测。",
        deps=deps,
    )

    data: PredictionOutput = result.output or PredictionOutput()
    branches = [
        PredictionBranch(
            title=b.get("title", ""),
            probability=b.get("probability", ""),
            storyline=b.get("storyline", ""),
            character_decisions=b.get("character_decisions", []),
            climax_point=b.get("climax_point", ""),
            foreshadowing_resolution=b.get("foreshadowing_resolution", []),
        )
        for b in (data.branches or [])
    ]
    if not branches:
        raise UpstreamError("ReACT 推演返回空内容")

    return PredictionResult(
        world_snapshot=snapshot,
        branches=branches,
        analysis_summary=data.analysis_summary or "",
        writing_suggestions=data.writing_suggestions or [],
        react_trace=result.react_trace,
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

