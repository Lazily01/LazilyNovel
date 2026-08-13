"""
小说走向预测服务（ReACT 模式 + 丰富故事状态）。

核心改进（学习 MiroFish 的严谨性，但适配小说场景）：
- assemble_story_state: 从图谱组装角色目标/关系张力/伏笔/冲突
- 预测 prompt: 条件性预测框架 + 引用要求 + 禁止编造
- ReACT 循环: 强制工具多样性 + 未用工具提示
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
    story_state_summary: str = ""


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


# ─── 故事状态组装 ────────────────────────────────────

async def assemble_story_state(story_id: int) -> WorldSnapshot:
    """从图谱组装丰富的故事状态。

    比 _world_state_to_snapshot 多了：
    - 角色关系（去重：A->B 和 B->A 只保留一条，不重复 fact）
    - 伏笔状态（只保留 pending）
    - 限制主要角色数量（避免 token 爆炸）
    """
    import asyncio
    from app.services.novel_graph_service import get_story_world_state
    from app.services.graph_query import list_graph_relationships

    # 真正并行获取（不是串行 await）
    world_state, rels_result = await asyncio.gather(
        get_story_world_state(story_id),
        list_graph_relationships(story_id),
    )
    all_relationships = rels_result.get("relationships", [])

    # 基础快照
    snapshot = _world_state_to_snapshot(world_state)

    # 按角色名分组关系（去重：A-B 只保留一条，每个角色看到对方 + fact）
    rels_by_char: dict[str, list[dict]] = {}
    seen_pairs: set[tuple[str, str]] = set()
    for rel in all_relationships:
        if not rel.get("is_valid", True):
            continue
        source = rel.get("source", "")
        target = rel.get("target", "")
        fact = rel.get("fact", "")
        rel_type = rel.get("relation_type", "")
        # 去重：A-B 和 B-A 视为同一条
        pair_key = tuple(sorted([source, target]))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)
        # 正向：source 看到 target
        rels_by_char.setdefault(source, []).append(
            {"target": target, "type": rel_type, "fact": fact}
        )
        # 反向：target 看到 source，复用同一 fact（不重复展开）
        rels_by_char.setdefault(target, []).append(
            {"target": source, "type": rel_type, "fact": fact}
        )

    # 分配关系到角色（每人最多 5 条，避免 prompt 爆长）
    for char in snapshot.characters:
        char.relationships = rels_by_char.get(char.name, [])[:5]

    # 限制主要角色数量（8 个主要角色足够预测）
    if len(snapshot.characters) > 8:
        snapshot.characters.sort(
            key=lambda c: (-len(c.relationships), -bool(c.role_type)),
        )
        snapshot.characters = snapshot.characters[:8]

    return snapshot


def _build_state_summary(snapshot: WorldSnapshot) -> str:
    """生成故事状态摘要（给前端展示「预测依据」）。"""
    parts = []
    char_names = [c.name for c in snapshot.characters[:8]]
    if char_names:
        parts.append(f"角色：{len(snapshot.characters)}个（{'/'.join(char_names)}）")
    if snapshot.conflicts:
        parts.append(f"活跃冲突：{len(snapshot.conflicts)}个")
    if snapshot.unsolved_foreshadowing:
        parts.append(f"待回收伏笔：{len(snapshot.unsolved_foreshadowing)}个")
    # 关系张力
    tensions = []
    for c in snapshot.characters[:5]:
        for r in c.relationships[:2]:
            if r.get("fact"):
                tensions.append(f"{c.name}↔{r.get('target', '')}")
    if tensions:
        parts.append(f"关系张力：{', '.join(tensions[:4])}")
    return " · ".join(parts) if parts else "暂无故事状态数据"


# ─── 世界状态格式化 ──────────────────────────────────

def _format_world_state(snapshot: WorldSnapshot) -> str:
    """把世界状态格式化为 LLM 可读的结构化文本。"""
    lines = []

    # 角色层：目标 + 性格 + 当前状态 + 关系
    lines.append("### 角色状态")
    for c in snapshot.characters:
        lines.append(
            f"- **{c.name}**（{c.role_type or '角色'}）"
        )
        if c.motivation:
            lines.append(f"  目标/动机：{c.motivation}")
        if c.personality:
            lines.append(f"  性格：{c.personality}")
        if c.current_state:
            lines.append(f"  当前处境：{c.current_state}")
        if c.behavior_tendency:
            lines.append(f"  行为倾向：{c.behavior_tendency}")
        # 关系张力（只展示有 fact 的）
        rel_lines = []
        for r in c.relationships[:5]:
            fact = r.get("fact", "")
            target = r.get("target", "")
            if fact and target:
                rel_lines.append(f"  → {target}：{fact}")
        if rel_lines:
            lines.extend(rel_lines)
        # 该角色的未解伏笔
        if c.unsolved_foreshadowing:
            lines.append(f"  相关伏笔：{'；'.join(c.unsolved_foreshadowing[:3])}")

    # 活跃冲突
    if snapshot.conflicts:
        lines.append("\n### 活跃冲突")
        for cf in snapshot.conflicts[:8]:
            lines.append(f"- {cf}")

    # 待回收伏笔
    if snapshot.unsolved_foreshadowing:
        lines.append("\n### 待回收伏笔（预测时应考虑收束方式）")
        for fs in snapshot.unsolved_foreshadowing[:8]:
            lines.append(f"- {fs}")

    # 近期事件
    if snapshot.recent_events:
        lines.append("\n### 近期关键事件")
        for ev in snapshot.recent_events[:6]:
            lines.append(f"- {ev}")

    if snapshot.tone_and_pacing:
        lines.append(f"\n### 叙事节奏：{snapshot.tone_and_pacing}")

    return "\n".join(lines)


# ─── ReACT 预测 ─────────────────────────────────────

class PredictionOutput(BaseModel):
    """ReACT 预测的结构化输出。"""
    branches: list[dict] = Field(default_factory=list)
    analysis_summary: str = ""
    writing_suggestions: list[str] = Field(default_factory=list)


@dataclass
class _AgentDeps:
    snapshot: WorldSnapshot
    story_id: int | None


async def _tool_insight_forge(ctx: RunContext[_AgentDeps], query: str) -> str:
    """深度洞察检索：把问题分解为多个子问题，从角色/情节/结构多维度检索。"""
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
    """广度搜索：获取实体间关系网络的全貌视图。"""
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
                labels = [lb for lb in n.get("labels", []) if lb not in ("Entity", "Node")]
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
                lines.append(f"  关系：{r.get('target', '')}({r.get('type', '')}) - {r.get('fact', '')}")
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


_REACT_SYSTEM_PROMPT = """你是一位资深小说编辑，正在用 ReACT 模式推演小说走向。

## 预测框架（重要）

你看到的「当前世界状态」是故事截至现在的真实状态。你的任务是预测：
**如果当前条件不变（角色目标/冲突/伏笔继续按现有轨迹发展），故事可能怎样发展？**

这不是"你建议怎么写"，而是"根据现有张力，故事自然往哪走"。

## 工作流程

1. 先调用检索工具获取更多细节（至少调用 2 次不同工具）
2. 混合使用不同工具，不要只用一种
3. 信息充分后生成 2-3 条差异化走向

## 预测要求

- **差异化**：走向之间要有真正的分歧（顺境/逆境/意外转折），不是同一方向的微调
- **角色决策必须有依据**：每个角色的决策必须引用其性格/动机/当前状态作为理由
  - 正确：「林晓选择正面硬刚，因为他性格冲动且动机是复仇」
  - 错误：「林晓决定隐忍」（没有解释为什么冲动的人会突然隐忍）
- **伏笔收束**：每条走向至少收束 1 个待回收伏笔，并说明收束方式
- **禁止编造**：不能凭空创造不存在的角色、设定或情节。所有预测必须基于世界状态中的事实
- **引用事实**：分析摘要中要引用角色动机、冲突、伏笔作为预测依据

## 输出格式

```json
{{
  "branches": [
    {{
      "title": "走向标题（4-8字）",
      "probability": "高/中/低",
      "storyline": "150-300字情节发展，有因果链和画面感",
      "character_decisions": [
        {{
          "character": "角色名（必须是世界状态中存在的）",
          "decision": "关键决策",
          "reason": "决策动机（引用角色性格/动机/当前状态）"
        }}
      ],
      "climax_point": "高潮/转折点",
      "foreshadowing_resolution": ["伏笔名：收束方式"]
    }}
  ],
  "analysis_summary": "50-100字，引用世界状态中的角色动机/冲突/伏笔",
  "writing_suggestions": ["2-3条建议"]
}}
```"""


async def forecast_with_react(
    snapshot: WorldSnapshot,
    cfg: TextModelConfig,
    story_id: int | None = None,
) -> PredictionResult:
    """ReACT 模式推演。"""
    from app.services.agent_base import create_agent, run_agent

    world_text = _format_world_state(snapshot)
    deps = _AgentDeps(snapshot=snapshot, story_id=story_id)

    agent = create_agent(
        cfg,
        instructions=_REACT_SYSTEM_PROMPT,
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
        f"## 当前世界状态\n{world_text}\n\n"
        f"请开始推演：先检索你需要的额外信息（至少 2 次不同工具），"
        f"再生成最终预测。",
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
        story_state_summary=_build_state_summary(snapshot),
    )


# ─── 本体自动生成 ────────────────────────────────────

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
      "attributes": [{{"name": "属性名（snake_case）", "description": "属性描述"}}]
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


# ─── 快速预测 ────────────────────────────────────────

_FAST_PREDICT_PROMPT = """你是一位资深小说编辑，根据以下信息快速推演剧情可能的下一步走向。

## 故事状态（来自作品记忆）
{story_state}

## 最近章节内容
{chapters_text}

## 预测要求

- 如果故事状态有数据，优先基于角色动机/关系/冲突预测，而不是只看章节文本
- 走向之间要差异化（顺境/逆境/意外转折）
- 角色决策必须符合已展现的性格和动机，并说明理由
- 禁止编造不存在的角色或设定
- 如果有待回收伏笔，至少在一条走向中考虑收束

请输出 JSON：
{{
  "branches": [
    {{
      "title": "走向标题",
      "probability": "高/中/低",
      "storyline": "150-300字情节发展",
      "character_decisions": [
        {{"character": "角色名", "decision": "关键决策", "reason": "决策动机（引用性格/动机）"}}
      ],
      "climax_point": "高潮/转折点",
      "foreshadowing_resolution": ["可能收束的伏笔及收束方式"]
    }}
  ],
  "analysis_summary": "50-100字综合分析",
  "writing_suggestions": ["给作者的写作建议"]
}}

输出纯 JSON，不要其他内容。"""


async def predict_fast(
    cfg: TextModelConfig,
    chapters_text: str,
    story_id: int | None = None,
) -> dict:
    """快速预测：如果图谱可用，附带故事状态；否则只用章节文本。"""
    story_state = "暂无图谱数据"
    state_summary = ""

    if story_id:
        try:
            snapshot = await assemble_story_state(story_id)
            story_state = _format_world_state(snapshot)
            state_summary = _build_state_summary(snapshot)
        except Exception:
            logger.debug("快速预测：图谱不可用，降级为纯文本预测")

    messages = [
        {"role": "system", "content": _FAST_PREDICT_PROMPT.format(
            story_state=story_state[:3000],
            chapters_text=chapters_text[:10000],
        )},
        {"role": "user", "content": "请基于以上信息快速推演走向。"},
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
        "story_state_summary": state_summary,
    }


# ─── 深度预测（ReACT + 图谱） ───────────────────────

async def predict_story_direction(
    cfg: TextModelConfig,
    *,
    story_id: int | None = None,
) -> dict:
    """ReACT 模式预测：组装丰富故事状态 + 多轮检索 + 预测。"""
    from app.services.novel_graph_service import get_graphiti

    if story_id is None:
        raise BadRequest("预测走向需要关联故事ID")

    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("知识图谱服务不可用，请先确认 Neo4j 已启动并构建知识图谱")

    # 组装丰富的故事状态（含角色关系、伏笔、冲突）
    snapshot = await assemble_story_state(story_id)
    if not snapshot.characters:
        raise BadRequest("知识图谱暂无数据，请先点击「同步作品记忆」")

    logger.info(
        "预测：故事状态已组装 - %d 角色, %d 冲突, %d 伏笔, %d 事件",
        len(snapshot.characters),
        len(snapshot.conflicts),
        len(snapshot.unsolved_foreshadowing),
        len(snapshot.recent_events),
    )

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
        "story_state_summary": result.story_state_summary,
    }


# ─── 世界状态转换 ────────────────────────────────────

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
        status = attrs.get("status", "pending")
        if status == "pending":
            name = node.get("name", "伏笔")
            summary = node.get("summary", "")
            foreshadowing.append(f"{name}：{summary[:80]}" if summary else name)

    conflicts = [e.get("fact", "") for e in world_state.get("conflicts", []) if e.get("fact")]
    recent_events = [e.get("fact", "") for e in world_state.get("recent_events", []) if e.get("fact")]

    return WorldSnapshot(
        characters=characters,
        recent_events=recent_events[:10],
        unsolved_foreshadowing=foreshadowing,
        conflicts=conflicts[:8],
        tone_and_pacing="",
    )
