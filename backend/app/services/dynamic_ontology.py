"""动态本体生成：LLM 根据小说类型自动设计实体/关系类型。

从 novel_graph_service.py 拆出。在灌入前调用一次 LLM 生成本体，
与固定本体合并（动态只作增量，绝不替换基础类型）。
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from pydantic import BaseModel, Field

from app.core.logging import get_logger
from app.services.graph_ontology import (
    NOVEL_EDGE_TYPE_MAP,
    NOVEL_EDGE_TYPES,
    NOVEL_ENTITY_TYPES,
    NOVEL_EXTRACTION_INSTRUCTIONS,
)

logger = get_logger("services.novel_graph")


_ONTOLOGY_PROMPT = """你是一个专业的知识图谱本体设计专家。你的任务是分析小说内容，设计适合**小说知识图谱**的实体类型和关系类型。

**重要：你必须输出有效的JSON格式数据，不要输出任何其他内容。**

## 核心任务背景

我们正在构建一个**小说创作辅助系统**的知识图谱。在这个系统中：
- 每个实体都是小说中出现的角色、势力、地点、物品或概念
- 实体之间有复杂的关系（师徒、敌对、联盟、伏笔等）
- 图谱会用于：走向预测、角色推演、角色访谈、伏笔追踪
- 需要支持10万字以上长篇小说的增量更新

小说类型：{genre}
小说时代：{era}
小说简介：{description}
前几章内容摘要：
{content_summary}

## 输出格式

请输出JSON格式，包含以下结构：

{{{{
  "entity_types": [
    {{{{
      "name": "实体类型名称（英文，PascalCase）",
      "description": "简短描述（中文，不超过100字符）",
      "attributes": [
        {{{{"name": "属性名（英文，snake_case）", "description": "属性描述（中文）"}}}}
      ]
    }}}}
  ],
  "edge_types": [
    {{{{
      "name": "关系类型名称（英文，UPPER_SNAKE_CASE）",
      "description": "简短描述（中文，不超过100字符）",
      "source_targets": [{{{{"source": "源实体类型", "target": "目标实体类型"}}}}],
      "attributes": [
        {{{{"name": "属性名（英文，snake_case）", "description": "属性描述（中文）"}}}}
      ]
    }}}}
  ],
  "extraction_instructions": "针对该类型小说的提取指南，中文，告诉LLM应重点关注什么"
}}}}

## 设计指南（极其重要！）

### 1. 实体类型设计

**数量要求：3-6个实体类型（系统会自动补全基础类型，你只需设计贴合作品的增量类型）**

**【极其重要】实体必须是"正文中可指代的具体对象"，禁止抽象概念**：
- ✅ 允许：角色（有名字或称谓）、地点、势力、物品、事件、伏笔/线索
- ❌ 禁止：情绪（Sadness）、心理特质（PsychologicalTrait）、艺术品（Artwork）、
  理论、概念、主题（"爱""命运"）、功法/境界等作为独立类型（它们应作为
  Character 或 Item 的属性，不单独成类）

**必须包含的基础类型（系统已保证，你不需要重复设计）**：
- `Character`: 任何角色人物（含称谓型角色：妈妈、父亲、地主、仆人等）
- `Location`: 地点/场景
- `Faction`: 势力/组织/门派
- `Foreshadowing`: 伏笔/悬念
- `Event`: 关键事件
- `Person`: 次要人物/路人兜底
- `Item`: 物品兜底

**你只需设计（0-3个贴合作品的增量类型）**：
- 只有当小说中反复出现、且上述基础类型无法覆盖的对象才新增
- 例如：仙侠文的"功法秘籍"可作为 Item 属性，不必单独成类

### 2. 关系类型设计

- 数量：0-3个增量关系（系统已保证基础关系）
- **必须覆盖的语义（系统已保证，不要重复设计）**：
  - 角色↔角色：RELATES_TO（敌对/盟友/师徒/亲缘/爱慕等，fact 里写具体关系）
  - 角色↔地点：LIVES_IN（居住/出生/来自/到访）
  - 角色↔事件：PARTICIPATES
  - 角色↔势力：BELONGS_TO
  - 事件↔地点：OCCURS_AT
  - 伏笔↔角色/事件：FORESHADOWED_BY
- **禁止**：把所有关系都归为一种（如全用 RELATES_TO）--必须按上述语义选择

### 3. 属性设计

- 每个实体类型2-4个关键属性
- **注意**：属性名不能使用 name、uuid、group_id、created_at、summary（系统保留字）
- 推荐使用：full_name、role_type、personality、motivation、ability、rank 等
- Character 必须包含属性：role_type(角色定位)、personality(性格)、motivation(动机)

### 4. 提取指南

extraction_instructions 应该针对小说类型给出具体的提取指导：
- 玄幻：重点关注修炼体系、实力对比、机缘奇遇
- 都市：重点关注社会关系、商业利益、情感纠葛
- 科幻：重点关注技术设定、文明冲突、伦理抉择
- 悬疑：重点关注线索链、人物秘密、时间线
- 通用：重点关注角色性格矛盾、关系变化、伏笔埋设
- **必须包含**：称谓型角色（妈妈/父亲/地主/仆人等）也要提取为实体；
  第一人称小说的"我/叙述者"用主角真名（找不到时叫"主角"）"""


def _pydantic_model_from_schema(name: str, schema: dict) -> type[BaseModel]:
    """从 JSON schema 动态创建 Pydantic 模型。

    注意：__annotations__ 必须是纯类型（str），字段默认值放类体。
    之前写成 (str, Field(...)) 元组导致 pydantic-core 无法生成 schema
    （"Unable to generate pydantic-core schema for (<class 'str'>, ...)"），
    动态本体一直降级到通用本体。
    """
    annotations: dict[str, Any] = {}
    defaults: dict[str, Any] = {}
    for attr in schema.get("attributes", []):
        attr_name = attr["name"]
        desc = attr.get("description", "")
        annotations[attr_name] = str
        defaults[attr_name] = Field(default="", description=desc)
    return type(
        name,
        (BaseModel,),
        {"__annotations__": annotations, **defaults},
    )


def _validate_ontology(ontology: dict) -> dict:
    """验证和修正本体定义（借鉴 MiroFish OntologyGenerator._validate_and_process）。"""
    RESERVED_ATTR_NAMES = {"name", "uuid", "group_id", "created_at", "summary"}

    # 确保必要字段存在
    if "entity_types" not in ontology:
        ontology["entity_types"] = []
    if "edge_types" not in ontology:
        ontology["edge_types"] = []
    if "extraction_instructions" not in ontology:
        ontology["extraction_instructions"] = NOVEL_EXTRACTION_INSTRUCTIONS

    # 实体类型名称转 PascalCase，属性名保留字修正，去重
    entity_name_map: dict[str, str] = {}
    seen_names: set[str] = set()
    deduped: list[dict] = []
    for et in ontology["entity_types"]:
        name = et.get("name", "")
        if not name:
            continue
        # 转 PascalCase
        pascal = _to_pascal_case(name)
        if name != pascal:
            entity_name_map[name] = pascal
        name = pascal
        if name in seen_names:
            continue
        seen_names.add(name)
        et["name"] = name
        # 属性名保留字修正
        for attr in et.get("attributes", []):
            attr_name = attr.get("name", "")
            if attr_name.lower() in RESERVED_ATTR_NAMES:
                attr["name"] = f"entity_{attr_name}"
        deduped.append(et)
    ontology["entity_types"] = deduped

    # 关系类型名称转 UPPER_SNAKE_CASE，source_targets 名称对齐
    for edge in ontology["edge_types"]:
        name = edge.get("name", "")
        if name:
            edge["name"] = name.upper()
        for st in edge.get("source_targets", []):
            src = st.get("source", "")
            tgt = st.get("target", "")
            if src in entity_name_map:
                st["source"] = entity_name_map[src]
            if tgt in entity_name_map:
                st["target"] = entity_name_map[tgt]
        for attr in edge.get("attributes", []):
            attr_name = attr.get("name", "")
            if attr_name.lower() in RESERVED_ATTR_NAMES:
                attr["name"] = f"entity_{attr_name}"

    # 确保包含 Character 类型（兜底）--Character 必须补全核心属性
    entity_names = {et["name"] for et in ontology["entity_types"]}
    if "Character" not in entity_names:
        ontology["entity_types"].insert(0, {
            "name": "Character",
            "description": "小说中的角色人物",
            "attributes": [
                {"name": "full_name", "description": "角色全名"},
                {"name": "role_type", "description": "角色定位（主角/配角/反派等）"},
                {"name": "personality", "description": "性格特点"},
                {"name": "motivation", "description": "核心动机"},
            ],
        })

    # 确保包含 Item 兜底类型
    if "Item" not in {et["name"] for et in ontology["entity_types"]}:
        ontology["entity_types"].append({
            "name": "Item",
            "description": "小说中出现的物品/道具，不属于其他具体类型时使用",
            "attributes": [
                {"name": "item_name", "description": "物品名称"},
                {"name": "description", "description": "物品描述"},
            ],
        })

    # 兜底类型（借鉴 MiroFish：具体类型 + 兜底类型，避免"路人/无名组织"漏提取）。
    # Person 收所有自然人--"妈妈/父亲/地主"等称谓型角色即使没被归入具体
    # 类型也必然落入 Person，不会丢失。
    fallbacks = [
        {
            "name": "Person",
            "description": "小说中的次要人物/路人/称谓型角色（如妈妈、父亲、地主、仆人等），不属于其他具体角色类型时使用",
            "attributes": [
                {"name": "full_name", "description": "人物姓名或称谓"},
                {"name": "role", "description": "身份或作用"},
            ],
        },
        {
            "name": "Organization",
            "description": "小说中的组织/团体/势力，不属于其他具体势力类型时使用",
            "attributes": [
                {"name": "org_name", "description": "组织名称"},
                {"name": "org_type", "description": "组织类型"},
            ],
        },
    ]
    existing_names = {et["name"] for et in ontology["entity_types"]}
    for fb in fallbacks:
        if fb["name"] not in existing_names:
            ontology["entity_types"].append(fb)
            existing_names.add(fb["name"])

    # 截断到上限后，重新确保关键兜底类型存在（Person 收称谓角色/路人、
    # Organization 收无名组织、Character 是核心实体）--如果截断砍掉了
    # 兜底，用末尾的普通类型替换补回。
    MAX_ENTITY_TYPES = 10
    MAX_EDGE_TYPES = 10
    if len(ontology["entity_types"]) > MAX_ENTITY_TYPES:
        ontology["entity_types"] = ontology["entity_types"][:MAX_ENTITY_TYPES]
    if len(ontology["edge_types"]) > MAX_EDGE_TYPES:
        ontology["edge_types"] = ontology["edge_types"][:MAX_EDGE_TYPES]

    critical_fallbacks = {et["name"] for et in ontology["entity_types"]} & {
        "Character", "Person", "Organization",
    }
    for required in ("Character", "Person", "Organization"):
        if required in critical_fallbacks:
            continue
        fb = next((f for f in fallbacks if f["name"] == required), None)
        if fb is None and required == "Character":
            fb = {
                "name": "Character",
                "description": "小说中的角色人物",
                "attributes": [
                    {"name": "full_name", "description": "角色全名"},
                    {"name": "role_type", "description": "角色定位（主角/配角/反派等）"},
                    {"name": "personality", "description": "性格特点"},
                    {"name": "motivation", "description": "核心动机"},
                ],
            }
        if fb is None:
            continue
        # 替换末尾一个非关键类型，保证不超上限
        if len(ontology["entity_types"]) >= MAX_ENTITY_TYPES:
            ontology["entity_types"].pop()
        ontology["entity_types"].insert(0, fb)

    return ontology


def _to_pascal_case(name: str) -> str:
    """将任意格式名称转为 PascalCase。"""
    parts = re.split(r'[^a-zA-Z0-9]+', name)
    words = []
    for part in parts:
        words.extend(re.sub(r'([a-z])([A-Z])', r'\1_\2', part).split('_'))
    return ''.join(w.capitalize() for w in words if w) or 'Unknown'


def _combine_extraction_instructions(dynamic_instructions: str | None) -> str:
    """保留固定质量约束，再追加本作品的类型专项提示。"""
    dynamic = (dynamic_instructions or "").strip()
    base = NOVEL_EXTRACTION_INSTRUCTIONS.strip()
    if not dynamic or dynamic == base:
        return NOVEL_EXTRACTION_INSTRUCTIONS
    return f"{base}\n\n## 本作品专项提取补充\n{dynamic}\n"


async def _generate_dynamic_ontology(
    genre: str,
    era: str,
    description: str,
    content_summary: list[dict],
) -> dict | None:
    """调用 LLM 生成动态本体，转为 Graphiti 所需格式。失败返回 None。"""
    from app.services.text_model import TextModelConfig, complete_chat
    from app.services import llm_endpoint_service
    from app.core.database import SessionLocal
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind

    # 获取活跃的文本端点
    db = SessionLocal()
    try:
        ep = db.query(LLMEndpoint).filter(
            LLMEndpoint.is_active == True,  # noqa: E712
            LLMEndpoint.kind == LLMEndpointKind.text,
        ).first()
        if not ep:
            logger.warning("动态本体：无活跃文本端点")
            return None
        api_key = llm_endpoint_service.decode_api_key(ep)
        cfg = TextModelConfig(
            api_key=api_key,
            base_url=ep.base_url,
            model=ep.model,
            protocol=getattr(ep, "protocol", "openai"),
        )
    finally:
        db.close()

    # 拼内容摘要
    summary_parts = []
    for ch in content_summary[:3]:
        content = ch.get("content", "")[:1000]
        if content:
            summary_parts.append(f"【{ch.get('title', '章节')}】{content}")
    content_text = "\n\n".join(summary_parts) or "暂无"

    messages = [
        {"role": "system", "content": _ONTOLOGY_PROMPT.format(
            genre=genre or "未指定", era=era or "未指定",
            description=description[:500] or "暂无", content_summary=content_text[:3000],
        )},
        {"role": "user", "content": "请生成本体定义。"},
    ]

    # 动态本体是可选增强，不能因上游持续返回推理数据或不结束响应，
    # 让整个图谱任务长时间卡在初始化阶段。双层超时后直接降级到基础本体。
    try:
        raw = await asyncio.wait_for(
            complete_chat(
                messages,
                cfg,
                timeout=35,
                max_tokens=2048,
                response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},
            ),
            timeout=40,
        )
    except TimeoutError:
        logger.warning("动态本体：LLM 超过 40 秒未完成，降级到基础本体")
        return None
    except Exception as exc:
        logger.warning("动态本体：LLM 调用失败，降级到基础本体: %s", exc)
        return None
    if not raw:
        logger.warning("动态本体：LLM 返回空")
        return None

    # 解析 JSON
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()

    try:
        ontology = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            logger.warning("动态本体：LLM 输出无 JSON（前200字符: %s）", raw[:200])
            return None
        try:
            ontology = json.loads(match.group(0))
        except json.JSONDecodeError:
            logger.warning("动态本体：JSON 解析失败（前200字符: %s）", raw[:200])
            return None

    # ── 验证和后处理（借鉴 MiroFish OntologyGenerator._validate_and_process） ──
    ontology = _validate_ontology(ontology)

    # ── 与固定本体合并（关键）：动态本体只作增量，绝不替换基础类型。
    #    否则 LLM 自由发挥会丢掉 LIVES_IN/RELATES_TO 等基础关系类型
    #    （关系全 RELATES_TO）和 Faction/Foreshadowing 实体类型
    #    （势力/伏笔漏提取），以及称谓型角色（妈妈/父亲）的 Person 兜底。
    entity_types: dict[str, type[BaseModel]] = dict(NOVEL_ENTITY_TYPES)
    edge_types: dict[str, type[BaseModel]] = dict(NOVEL_EDGE_TYPES)
    edge_type_map: dict[tuple[str, str], list[str]] = {
        k: list(v) for k, v in NOVEL_EDGE_TYPE_MAP.items()
    }
    # 固定类型在前（保底），动态类型在后（增量）；去重同名
    seen_entity = set(entity_types)
    for et in ontology.get("entity_types", []):
        type_name = et["name"]
        if type_name in seen_entity:
            continue
        seen_entity.add(type_name)
        entity_types[type_name] = _pydantic_model_from_schema(type_name, et)
    seen_edge = set(edge_types)
    for edge in ontology.get("edge_types", []):
        edge_name = edge["name"]
        if edge_name in seen_edge:
            continue
        seen_edge.add(edge_name)
        edge_types[edge_name] = _pydantic_model_from_schema(edge_name, edge)
        for st in edge.get("source_targets", []):
            key = (st["source"], st["target"])
            edge_type_map.setdefault(key, [])
            if edge_name not in edge_type_map[key]:
                edge_type_map[key].append(edge_name)

    extraction_instructions = _combine_extraction_instructions(
        ontology.get("extraction_instructions")
    )

    return {
        "entity_types": entity_types,
        "edge_types": edge_types,
        "edge_type_map": edge_type_map,
        "extraction_instructions": extraction_instructions,
    }
