"""小说知识图谱服务（门面模块）。

本文件已拆分为 6 个子模块，这里仅做 re-export 保持向后兼容：
  from app.services.novel_graph_service import search_graph  # 仍可用

新代码建议直接 import 子模块：
  from app.services.graph_search import search_graph
  from app.services.graph_ingest import ingest_chapters

子模块职责：
  graph_ontology.py      - 实体/关系类型定义 + 提取指令
  graphiti_client.py     - Graphiti 单例管理 + reranker 探测
  graph_ingest.py        - 分章灌入 + 构建中断机制
  graph_search.py        - 图谱检索 + 实体查询 + 伏笔管理 + 世界状态
  graph_merge.py         - 实体合并去重（同名 + LLM 别名归并）
  dynamic_ontology.py    - LLM 动态本体生成
"""
from __future__ import annotations

# ─── 本体定义 ────────────────────────────────────────
from app.services.graph_ontology import (
    NOVEL_EDGE_TYPE_MAP,
    NOVEL_EDGE_TYPES,
    NOVEL_ENTITY_TYPES,
    NOVEL_EXTRACTION_INSTRUCTIONS,
    BelongsToEdge,
    CharacterEntity,
    EventEntity,
    FactionEntity,
    ForeshadowedByEdge,
    ForeshadowingEntity,
    LocationEntity,
    OccursAtEdge,
    ParticipatesEdge,
    RelationshipEdge,
)

# ─── Graphiti 客户端管理 ─────────────────────────────
from app.services.graphiti_client import (
    close_graphiti,
    get_graphiti,
)

# ─── 构建中断 + 分章灌入 ─────────────────────────────
from app.services.graph_ingest import (
    cancel_graph_build,
    ingest_chapters,
)

# ─── 图谱检索 + 实体查询 + 伏笔管理 + 世界状态 ──────
from app.services.graph_search import (
    detect_foreshadowing_transitions,
    get_all_characters,
    get_character_relationships,
    get_foreshadowing,
    get_foreshadowing_transitions,
    get_story_world_state,
    search_graph,
    set_foreshadowing_status_manual,
)

# ─── 实体合并去重 ────────────────────────────────────
from app.services.graph_merge import (  # noqa: F401
    _alias_name_priority,
    merge_alias_entities,
    merge_duplicate_entities,
)

# ─── 动态本体生成 ────────────────────────────────────
from app.services.dynamic_ontology import (  # noqa: F401
    _generate_dynamic_ontology,
    _pydantic_model_from_schema,
    _to_pascal_case,
    _validate_ontology,
)

__all__ = [
    # 本体定义
    "NOVEL_ENTITY_TYPES",
    "NOVEL_EDGE_TYPES",
    "NOVEL_EDGE_TYPE_MAP",
    "NOVEL_EXTRACTION_INSTRUCTIONS",
    "CharacterEntity",
    "LocationEntity",
    "FactionEntity",
    "ForeshadowingEntity",
    "EventEntity",
    "RelationshipEdge",
    "ParticipatesEdge",
    "BelongsToEdge",
    "OccursAtEdge",
    "ForeshadowedByEdge",
    # Graphiti 客户端
    "get_graphiti",
    "close_graphiti",
    # 构建中断 + 灌入
    "cancel_graph_build",
    "ingest_chapters",
    # 检索 + 查询 + 伏笔 + 世界状态
    "search_graph",
    "get_all_characters",
    "get_character_relationships",
    "get_foreshadowing",
    "detect_foreshadowing_transitions",
    "get_foreshadowing_transitions",
    "set_foreshadowing_status_manual",
    "get_story_world_state",
    # 合并去重
    "merge_duplicate_entities",
    "merge_alias_entities",
    "_alias_name_priority",
    # 动态本体（测试直接 import 这些私有函数）
    "_generate_dynamic_ontology",
    "_pydantic_model_from_schema",
    "_validate_ontology",
    "_to_pascal_case",
]
