"""
深度洞察检索服务（借鉴 MiroFish InsightForge）。

核心思路：
1. LLM 将一个复杂问题分解为多个子问题
2. 每个子问题从不同维度在图谱中检索（语义/BM25/图遍历）
3. 合并去重，返回最全面的检索结果

用 graphiti-core 的 SearchConfig 精细控制检索策略，
而非 Zep Cloud 的 client.graph.search()。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.services.novel_graph_service import search_graph

logger = get_logger("services.insight_forge")


# ─── 数据结构 ────────────────────────────────────────

@dataclass
class SubQueryResult:
    """单个子问题的检索结果。"""
    sub_query: str
    facts: list[str] = field(default_factory=list)
    entities: list[dict] = field(default_factory=list)
    relationships: list[str] = field(default_factory=list)

    def to_text(self) -> str:
        parts = [f"【子问题】{self.sub_query}"]
        if self.facts:
            parts.append("相关事实：")
            for i, f in enumerate(self.facts, 1):
                parts.append(f"  {i}. {f}")
        if self.entities:
            parts.append("相关实体：")
            for e in self.entities:
                name = e.get("name", "?")
                labels = [lb for lb in e.get("labels", []) if lb not in ("Entity", "Node")]
                summary = e.get("summary", "")
                label_str = f"({','.join(labels)})" if labels else ""
                parts.append(f"  - {name}{label_str}: {summary}")
        if self.relationships:
            parts.append("关系链：")
            for r in self.relationships:
                parts.append(f"  - {r}")
        return "\n".join(parts)


@dataclass
class InsightForgeResult:
    """深度洞察检索完整结果。"""
    query: str
    sub_queries: list[str] = field(default_factory=list)
    sub_results: list[SubQueryResult] = field(default_factory=list)
    all_facts: list[str] = field(default_factory=list)
    all_entities: list[dict] = field(default_factory=list)
    total_facts: int = 0
    total_entities: int = 0
    total_relationships: int = 0

    def to_text(self) -> str:
        parts = [
            "## 深度洞察分析",
            f"分析问题: {self.query}",
            f"数据统计: {self.total_facts}条事实, {self.total_entities}个实体, {self.total_relationships}条关系",
        ]
        if self.sub_queries:
            parts.append("\n### 分析维度")
            for i, sq in enumerate(self.sub_queries, 1):
                parts.append(f"  {i}. {sq}")
        for sr in self.sub_results:
            parts.append(f"\n{sr.to_text()}")
        return "\n".join(parts)


# ─── 子问题分解 Prompt ────────────────────────────────

_DECOMPOSE_PROMPT = """你是一位小说分析专家。请将以下关于小说的分析问题，分解为3-5个不同维度的子问题。

每个子问题应从不同角度深入挖掘，覆盖：
- 角色层面（性格、动机、关系变化）
- 情节层面（事件因果、转折点、伏笔）
- 结构层面（叙事节奏、冲突张力、主题呼应）

原始问题：{query}

当前小说概要：{context}

输出纯JSON数组，每个元素是一个子问题字符串。不要输出其他内容。
例如：["张三的性格弱点是什么？", "张三和李四的关系如何演变？", "张三面临的最大困境是什么？"]"""


# ─── 核心实现 ────────────────────────────────────────

async def insight_forge(
    story_id: int,
    query: str,
    context: str = "",
    max_sub_queries: int = 5,
) -> InsightForgeResult:
    """深度洞察检索。

    1. LLM分解子问题
    2. 每个子问题在图谱中多维度检索
    3. 合并去重
    """
    result = InsightForgeResult(query=query)

    # ── Step 1: 分解子问题 ──
    sub_queries = await _decompose_query(query, context, max_sub_queries)
    result.sub_queries = sub_queries
    if not sub_queries:
        # 降级：直接用原问题检索
        sub_queries = [query]

    # ── Step 2: 逐个检索 ──
    seen_facts: set[str] = set()
    seen_entity_names: set[str] = set()

    for sq in sub_queries:
        raw = await search_graph(story_id, sq, num_results=15)
        sr = SubQueryResult(sub_query=sq)

        # 提取事实
        for edge in raw.get("edges", []):
            fact = edge.get("fact", "")
            if fact and fact not in seen_facts:
                seen_facts.add(fact)
                sr.facts.append(fact)

        # 提取实体
        for node in raw.get("nodes", []):
            name = node.get("name", "")
            if name and name not in seen_entity_names:
                seen_entity_names.add(name)
                sr.entities.append(node)

        # 提取关系
        for edge in raw.get("edges", []):
            fact = edge.get("fact", "")
            source = edge.get("source_node_uuid", "")
            target = edge.get("target_node_uuid", "")
            if source and target and fact:
                sr.relationships.append(fact)

        result.sub_results.append(sr)

    # ── Step 3: 合并 ──
    result.all_facts = list(seen_facts)
    result.all_entities = [
        n for n in (sr.entities for sr in result.sub_results)
        for n in n
    ]
    # 去重实体
    unique_entities: list[dict] = []
    seen: set[str] = set()
    for e in result.all_entities:
        name = e.get("name", "")
        if name not in seen:
            seen.add(name)
            unique_entities.append(e)
    result.all_entities = unique_entities

    result.total_facts = len(result.all_facts)
    result.total_entities = len(result.all_entities)
    result.total_relationships = sum(
        len(sr.relationships) for sr in result.sub_results
    )

    return result


async def _decompose_query(
    query: str, context: str, max_sub_queries: int,
) -> list[str]:
    """用 LLM 分解查询为子问题。"""
    from app.services.text_model import TextModelConfig, complete_chat
    from app.services import llm_endpoint_service
    from app.core.database import SessionLocal
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind

    db = SessionLocal()
    try:
        ep = db.query(LLMEndpoint).filter(
            LLMEndpoint.is_active == True,  # noqa: E712
            LLMEndpoint.kind == LLMEndpointKind.text,
        ).first()
        if not ep:
            return []
        api_key = llm_endpoint_service.decode_api_key(ep)
        cfg = TextModelConfig(
            api_key=api_key, base_url=ep.base_url, model=ep.model,
            protocol=getattr(ep, "protocol", "openai"),
        )
    finally:
        db.close()

    prompt = _DECOMPOSE_PROMPT.format(
        query=query,
        context=(context or "暂无概要")[:2000],
    )
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": "请分解问题。"},
    ]

    try:
        raw = await complete_chat(messages, cfg, timeout=30, max_tokens=1024)
        if not raw:
            return []
        raw = raw.strip()
        if raw.startswith("```"):
            lines = raw.split("\n")
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            raw = "\n".join(lines).strip()
        sub_queries = json.loads(raw)
        if isinstance(sub_queries, list):
            return [str(q).strip() for q in sub_queries[:max_sub_queries] if str(q).strip()]
        return []
    except Exception as e:
        logger.warning("子问题分解失败: %s", e)
        return []


# ─── 广度搜索（Panorama） ────────────────────────────

async def panorama_search(
    story_id: int,
    query: str,
    num_results: int = 30,
) -> dict:
    """广度搜索：获取全貌视图，尽可能多返回相关实体和关系。"""
    # 用多个关键词同时搜索，合并结果
    queries = [query]
    # 自动扩展搜索词
    short_queries = query.replace("和", " ").replace("与", " ").replace("的", " ").split()
    queries.extend([q for q in short_queries if len(q) > 1])

    all_nodes: dict[str, dict] = {}
    all_edges: dict[str, dict] = {}

    for q in queries:
        raw = await search_graph(story_id, q, num_results=num_results)
        for node in raw.get("nodes", []):
            uuid = node.get("uuid", "")
            if uuid and uuid not in all_nodes:
                all_nodes[uuid] = node
        for edge in raw.get("edges", []):
            uuid = edge.get("uuid", "")
            if uuid and uuid not in all_edges:
                all_edges[uuid] = edge

    return {
        "nodes": list(all_nodes.values()),
        "edges": list(all_edges.values()),
        "total_nodes": len(all_nodes),
        "total_edges": len(all_edges),
        "active_facts": [e.get("fact", "") for e in all_edges.values() if e.get("fact")],
    }
