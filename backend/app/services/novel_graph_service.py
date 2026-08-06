"""
小说知识图谱服务。

基于 Graphiti + Neo4j，将小说分章灌入知识图谱，自动提取：
- 人物（Character）：姓名、性格、动机、当前状态
- 地点（Location）：场景描述
- 势力/组织（Faction）：阵营、目标
- 事件（Event）：关键情节
- 伏笔（Foreshadowing）：已埋/已收/悬而未决

支持 10 万字级别：分章灌入，图谱自动关联跨章同一实体。
推演时用图谱检索替代全文截断，精准召回。
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.logging import get_logger
from app.exceptions import BadRequest

logger = get_logger("services.novel_graph")


# ─── 小说本体定义（Graphiti 用 Pydantic 模型定义实体/关系类型） ──────

class CharacterEntity(BaseModel):
    """小说角色"""
    full_name: str = Field(description="角色全名")
    role_type: str = Field(description="主角/配角/反派/导师/路人等")
    personality: str = Field(description="性格核心词，2-3个")
    motivation: str = Field(description="该角色目前最核心的动机/目标")
    behavior_tendency: str = Field(description="主动/被动、合作/对抗、理性/感性")
    current_state: str = Field(description="该角色当前处境，一句话概括")


class LocationEntity(BaseModel):
    """地点/场景"""
    location_name: str = Field(description="地点名称")
    description: str = Field(description="场景描述")
    era: str = Field(default="", description="时代背景")


class FactionEntity(BaseModel):
    """势力/组织"""
    faction_name: str = Field(description="势力名称")
    goal: str = Field(description="势力核心目标")
    stance: str = Field(default="", description="立场倾向")


class ForeshadowingEntity(BaseModel):
    """伏笔/悬念"""
    content: str = Field(description="伏笔内容")
    status: str = Field(description="已埋/已收/悬而未决")
    related_characters: str = Field(default="", description="关联角色，逗号分隔")


class EventEntity(BaseModel):
    """关键事件"""
    event_name: str = Field(description="事件概述")
    chapter: str = Field(default="", description="发生在哪一章")
    impact: str = Field(default="", description="事件影响")


# 关系类型
class RelationshipEdge(BaseModel):
    """角色关系"""
    relation_type: str = Field(description="关系类型：敌对/盟友/暗恋/师徒/亲子/从属等")
    description: str = Field(default="", description="关系补充说明")


class ParticipatesEdge(BaseModel):
    """参与关系（角色↔事件）"""
    role: str = Field(description="在该事件中的角色：发起者/受害者/旁观者等")


class BelongsToEdge(BaseModel):
    """从属关系（角色↔势力）"""
    position: str = Field(default="", description="在势力中的地位")


class OccursAtEdge(BaseModel):
    """发生地点（事件↔地点）"""
    time_hint: str = Field(default="", description="时间线索")


class ForeshadowedByEdge(BaseModel):
    """伏笔关联（伏笔↔角色/事件）"""
    hint: str = Field(default="", description="伏笔线索描述")


# 注册本体
NOVEL_ENTITY_TYPES: dict[str, type[BaseModel]] = {
    "Character": CharacterEntity,
    "Location": LocationEntity,
    "Faction": FactionEntity,
    "Foreshadowing": ForeshadowingEntity,
    "Event": EventEntity,
}

NOVEL_EDGE_TYPES: dict[str, type[BaseModel]] = {
    "RELATES_TO": RelationshipEdge,
    "PARTICIPATES": ParticipatesEdge,
    "BELONGS_TO": BelongsToEdge,
    "OCCURS_AT": OccursAtEdge,
    "FORESHADOWED_BY": ForeshadowedByEdge,
    "LIVES_IN": OccursAtEdge,  # 角色所在地点（居住/来自/到访）
}

# 关系方向映射：(source_type, target_type) -> [edge_type_names]
NOVEL_EDGE_TYPE_MAP: dict[tuple[str, str], list[str]] = {
    ("Character", "Character"): ["RELATES_TO"],
    ("Character", "Event"): ["PARTICIPATES"],
    ("Character", "Faction"): ["BELONGS_TO"],
    ("Character", "Foreshadowing"): ["FORESHADOWED_BY"],
    ("Character", "Location"): ["LIVES_IN"],
    ("Location", "Character"): ["LIVES_IN"],
    ("Event", "Location"): ["OCCURS_AT"],
    ("Event", "Foreshadowing"): ["FORESHADOWED_BY"],
}

# 自定义提取指令（告诉 LLM 怎么从小说中提取）
NOVEL_EXTRACTION_INSTRUCTIONS = """
你正在分析一部小说。请从文本中提取以下类型的实体和关系：

实体类型：
- Character（角色）：小说中出现的人物，提取其姓名、性格、动机、当前处境
- Location（地点）：故事发生的场景地点
- Faction（势力）：组织、阵营、帮派
- Foreshadowing（伏笔）：已埋下但尚未收束的悬念、预言、暗示
- Event（事件）：关键情节转折点

关系类型（必须按实体类型选择，禁止一律用 RELATES_TO）：
- RELATES_TO：角色↔角色（敌对/盟友/暗恋/师徒/亲子/主仆等，fact 里写明具体关系）
- PARTICIPATES：角色↔事件（参与/经历/目睹）
- BELONGS_TO：角色↔势力（从属/加入/效力）
- OCCURS_AT：事件↔地点（发生在某处）
- FORESHADOWED_BY：伏笔↔角色/事件（关联）
- LIVES_IN：角色↔地点（居住/出生/来自/到访某地）

注意：
1. 角色名必须使用全名/常用名，不要带"同学""小姐""老板"等称谓后缀
   正确：秦朝 ｜ 错误：秦朝同学、秦老板
2. 【名字一致性——极其重要】同一个角色在全文出现时，必须始终使用完全相同的名字：
   - 禁止用不同叫法指代同一人（"卡佳"和"公爵的女儿"和"卡佳小姐"必须统一为一个名字）
   - 如果角色有全名+简称（如"叶戈尔·叶菲莫夫"简称"叶菲莫夫"），全篇统一用全名或统一用简称，禁止混用
   - 不确定是否同一人时，优先合并为同一名字，不要创建近似实体
   - 关系提取时引用的实体名，必须和实体列表里的名字逐字一致（否则关系会被丢弃）
3. 【叙事视角词不是角色名——极其重要】
   - 第一人称小说中，"我/叙述者/旁白"指主角本人：
     文中出现主角名字时，统一用真名（如"涅朵奇卡"），禁止命名为"叙述者"或"我"
     全文找不到主角名字时，命名为"主角"
   - "作者""作家""旁白""叙述者"等叙事视角词不是角色，不要提取为实体
   - 第三人称小说正常按角色名提取，不受此条影响
3.5 【本名优先，称谓即名字——极其重要】
   - 角色**有本名**必须用本名作为实体名（如"涅朵奇卡""叶戈尔·叶菲莫夫"）
   - 角色**没有本名**、文中只用称谓称呼（如"妈妈""地主""伯爵""继父""乐队长"）——
     直接用该称谓作为实体名，不要在称谓后加限定（禁止"涅朵奇卡的妈妈"这种，
     就叫"妈妈"；全文只有一个妈妈时尤其如此）
   - 禁止用"主角""叙述者"等泛化视角词代替称谓
4. 【关系目标必须真实——极其重要】
   - 关系的 source/target 必须是指向实体列表中的真实实体，禁止把修饰语/定语当实体
   - 错误示例："生于意大利的乐队长" → 关系目标是"意大利" ❌（意大利是修饰语）
   - 正确示例："生于意大利的乐队长" → 关系目标是"意大利乐队长"（该角色的名字）✅
   - 只有真正的场景地点（小说中反复出现的空间）才提取为 Location 实体
5. 伏笔状态必须准确标注：
   - pending（已埋）：刚在本章首次埋下，尚未有任何回应
   - paid_off（已收）：之前埋下的伏笔在本章被明确回应/揭晓
   - dropped（已废弃）：该伏笔线索已明确被作者抛弃或不再成立
   重要：如果一条伏笔在前几章是 pending，但本章给出了回应，必须将其 status 改为 paid_off 并说明回应的内容
   重要：如果一条伏笔在前几章是 pending，本章继续铺垫但未揭晓，保持 pending 并更新 content 补充新的铺垫细节
6. 性格和动机要基于文本描述，不要臆造
7. 关系提取要全面：找出所有角色之间的明确关系（亲属/敌对/师徒/主仆/爱慕/共事等），
   以及角色与势力、地点、事件、伏笔的关联。宁可多提，不要遗漏明显关系。
"""


# ─── Graphiti 客户端管理 ─────────────────────────────

_graphiti_instance = None
# 保护 _graphiti_instance 的首次初始化路径。
# 没有锁时的问题：两个并发请求同时读到 _graphiti_instance is None，会各自跑一次
# Graphiti() + build_indices_and_constraints()，导致 Neo4j 端被双初始化（索引/约束
# 重复创建），并占双倍 LLM 资源。加锁后第二个调用者会等第一个初始化完，直接复用同一实例。
_graphiti_init_lock = asyncio.Lock()
# cross_encoder reranker 是否可用（部分端点 /rerank 响应格式不兼容，
# 首次调用报 zip 长度错误时置 False，检索回退 rrf）
_cross_encoder_available = True


async def get_graphiti():
    """获取或创建 Graphiti 单例。Neo4j 不可用时返回 None。

    使用 double-check 模式：
    1. 快路径：无锁读 _graphiti_instance，已初始化直接返回（绝大多数调用走这里）
    2. 慢路径：加锁后再次检查（防止两个并发都进入初始化分支）
    """
    global _graphiti_instance
    if not settings.graphiti_enabled:
        return None
    if _graphiti_instance is not None:
        return _graphiti_instance

    async with _graphiti_init_lock:
        # 锁内 double-check：可能上一个等锁的请求已经初始化好了
        if _graphiti_instance is not None:
            return _graphiti_instance

        try:
            from graphiti_core import Graphiti
            from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
            from graphiti_core.llm_client.config import LLMConfig

            # 用后端已配置的 LLM 端点作为 Graphiti 的 LLM
            from app.services import llm_endpoint_service
            from app.services.graphiti_compat import ChatCompletionsClient
            from app.core.database import SessionLocal

            db = SessionLocal()
            try:
                from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
                ep = db.query(LLMEndpoint).filter(
                    LLMEndpoint.is_active == True,
                    LLMEndpoint.kind == LLMEndpointKind.text
                ).first()
                if not ep:
                    logger.warning("未找到活跃的文本端点，Graphiti 无法初始化")
                    return None

                api_key = llm_endpoint_service.decode_api_key(ep)

                # Graphiti 的提取客户端只支持 OpenAI 兼容协议
                if getattr(ep, "protocol", "openai") == "anthropic":
                    logger.warning(
                        "当前激活的文本端点「%s」使用 Anthropic 原生协议，"
                        "Graphiti 图谱构建需要 OpenAI 兼容端点，可能无法正常工作",
                        ep.name,
                    )

                llm_config = LLMConfig(
                    api_key=api_key,
                    model=ep.model,
                    base_url=ep.base_url,
                    small_model=ep.model,  # 避免回退到 Graphiti 默认的 gpt-4.1-nano
                )
                # 提取模式默认 json_object（兼容所有模型）：json_schema 需要
                # 模型显式支持 response_format json_schema（豆包/GLM 等不支持），
                # 会导致灌入全部失败。UI 可选 json_schema 提升质量。
                extraction_mode = getattr(ep, "extraction_mode", "json_object") or "json_object"
                llm_client = ChatCompletionsClient(config=llm_config, extraction_mode=extraction_mode)
                logger.info("Graphiti 提取模式: %s", extraction_mode)

                # Embedding：优先 UI 端点 > Ollama > 本地 BGE-M3
                from app.services.embedding_service import build_embedder_auto, build_embedder_from_endpoint
                emb_ep = db.query(LLMEndpoint).filter(
                    LLMEndpoint.is_active == True,
                    LLMEndpoint.kind == LLMEndpointKind.embedding
                ).first()
                if emb_ep:
                    emb_api_key = llm_endpoint_service.decode_api_key(emb_ep)
                    embedder = build_embedder_from_endpoint(
                        base_url=emb_ep.base_url,
                        api_key=emb_api_key,
                        model=emb_ep.model,
                    )
                else:
                    embedder = build_embedder_auto()

                # reranker 仅在检索时使用，复用聊天模型；灌入阶段不触发。
                # 部分端点（火山 glm-5.2 等）的 /rerank 响应格式与
                # OpenAIRerankerClient 期望不符（zip 长度不匹配报错）——
                # 初始化失败时降级为 None，检索回退 rrf。
                global _cross_encoder_available
                try:
                    cross_encoder = OpenAIRerankerClient(config=llm_config)
                    _cross_encoder_available = True
                except Exception as e:
                    logger.warning("cross_encoder 初始化失败，检索将回退 rrf: %s", e)
                    cross_encoder = None
                    _cross_encoder_available = False
            finally:
                db.close()

            graphiti = Graphiti(
                uri=settings.neo4j_uri,
                user=settings.neo4j_user,
                password=settings.neo4j_password,
                llm_client=llm_client,
                embedder=embedder,
                cross_encoder=cross_encoder,
            )

            # 首次初始化：创建索引和约束
            await graphiti.build_indices_and_constraints()

            _graphiti_instance = graphiti
            logger.info("Graphiti 初始化成功，连接 %s", settings.neo4j_uri)
            return graphiti
        except Exception as e:
            logger.warning("Graphiti 初始化失败（Neo4j 可能未启动）: %s", e)
            return None


async def close_graphiti():
    """关闭 Graphiti 连接。"""
    global _graphiti_instance
    if _graphiti_instance is not None:
        await _graphiti_instance.close()
        _graphiti_instance = None


# ─── 构建中断机制 ────────────────────────────────────

# 进程内取消标志：{story_id: True}
_cancel_flags: dict[int, bool] = {}

def cancel_graph_build(story_id: int) -> None:
    """标记某故事的图谱构建任务为已取消。"""
    _cancel_flags[story_id] = True

def is_graph_build_cancelled(story_id: int) -> bool:
    """检查图谱构建是否已被取消。"""
    return _cancel_flags.get(story_id, False)

def clear_cancel_flag(story_id: int) -> None:
    """清除取消标志（构建开始时调用）。"""
    _cancel_flags.pop(story_id, None)


# ─── 分章灌入图谱 ────────────────────────────────────

async def ingest_chapters(
    story_id: int,
    chapters: list[dict],
    *,
    genre: str = "",
    era: str = "",
    description: str = "",
    progress_callback: Callable[[int, str], None] | None = None,
    parallel_batch: int | None = None,
) -> dict:
    """将小说章节分批灌入知识图谱。

    chapters: [{"index": 0, "title": "...", "content": "..."}]
    genre/era/description: 用于自动生成本体，为空则使用默认通用本体
    progress_callback: (progress_0_100, message) → 进度回调
    parallel_batch: 每批并行章节数（1-8），默认 settings.graph_parallel_batch
    返回灌入统计。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("知识图谱服务不可用，请确认 Neo4j 已启动")

    # 启动新任务时清除旧的取消标志（必须在动态本体之前：否则上次中断的
    # flag 残留会让新任务一启动就误判为「已中断」，跳过本体生成）。
    clear_cancel_flag(story_id)

    # ── 根据小说类型自动生成本体，失败则降级到通用本体 ──
    entity_types = NOVEL_ENTITY_TYPES
    edge_types = NOVEL_EDGE_TYPES
    edge_type_map = NOVEL_EDGE_TYPE_MAP
    extraction_instructions = NOVEL_EXTRACTION_INSTRUCTIONS

    if genre or era or description:
        try:
            # 动态本体是 LLM 长调用（最长60秒），期间也要响应中断
            if is_graph_build_cancelled(story_id):
                logger.info("动态本体生成前检测到中断，跳过本体生成")
            else:
                dynamic_ontology = await _generate_dynamic_ontology(
                    genre=genre, era=era, description=description,
                    content_summary=chapters[:3],  # 用前3章作为内容参考
                )
                if dynamic_ontology:
                    entity_types = dynamic_ontology["entity_types"]
                    edge_types = dynamic_ontology["edge_types"]
                    edge_type_map = dynamic_ontology["edge_type_map"]
                    extraction_instructions = dynamic_ontology["extraction_instructions"]
                    logger.info("使用动态本体（%s/%s）: %s", genre, era, list(entity_types.keys()))
        except Exception as e:
            logger.warning(
                "动态本体生成失败，降级到通用本体: %s", e, exc_info=True
            )

    group_id = f"story_{story_id}"
    total_entities = 0
    total_edges = 0
    failed_chunks = 0
    failed_details: list[dict] = []
    all_episode_uuids: list[str] = []
    completed_chapters = 0
    cancelled = False  # 是否被用户中断

    from app.utils.text_chunking import split_text_into_chunks
    from graphiti_core.nodes import EpisodeType

    # 过滤有效章节并预分段（IO 操作前置，避免并行时重复计算）
    valid_chapters = []
    for ch in chapters:
        content = ch.get("content", "")
        if not content.strip():
            continue
        content_chunks = split_text_into_chunks(content, chunk_size=4000, overlap=300)
        if not content_chunks:
            continue
        valid_chapters.append({
            "index": ch.get("index", 0),
            "title": ch.get("title", f"第{ch.get('index', 0) + 1}章"),
            "chunks": content_chunks,
        })

    total_chapters = len(valid_chapters)
    if total_chapters == 0:
        return {
            "story_id": story_id,
            "chapters_ingested": 0,
            "total_entities": 0,
            "total_edges": 0,
            "failed_chunks": 0,
            "episode_uuids": [],
        }

    # ── 分批并行灌入 ──
    BATCH_SIZE = max(1, min(8, parallel_batch or settings.graph_parallel_batch))

    if progress_callback:
        progress_callback(10, f"已获取 {total_chapters} 个有效章节，并行灌入（每批{BATCH_SIZE}章）…")

    async def _ingest_single_chapter(
        ch: dict,
        prev_episode_uuids: list[str] | None,
    ) -> tuple[list[str], int, int, list[dict]]:
        """灌入单个章节（内部串行处理分段），返回 (episode_uuids, entities, edges, failed_details)。"""
        idx = ch["index"]
        title = ch["title"]
        chapter_uuids: list[str] = []
        ch_entities = 0
        ch_edges = 0
        ch_failed: list[dict] = []

        for chunk_idx, chunk in enumerate(ch["chunks"]):
            if is_graph_build_cancelled(story_id):
                return chapter_uuids, ch_entities, ch_edges, ch_failed  # 中断：返回已灌入的部分
            chunk_suffix = f"（第{chunk_idx + 1}/{len(ch['chunks'])}段）" if len(ch["chunks"]) > 1 else ""
            name = f"第{idx + 1}章 {title}{chunk_suffix}"

            try:
                # 上下文窗口：10段（原3段对大长篇严重不足，导致同名实体无法跨章合并）
                context_uuids = (chapter_uuids + (prev_episode_uuids or []))[-10:] or None
                result = await graphiti.add_episode(
                    name=name,
                    episode_body=chunk,
                    source_description=f"小说章节：{name}",
                    reference_time=datetime.now(timezone.utc),
                    source=EpisodeType.text,
                    group_id=group_id,
                    entity_types=entity_types,
                    edge_types=edge_types,
                    edge_type_map=edge_type_map,
                    custom_extraction_instructions=extraction_instructions,
                    previous_episode_uuids=context_uuids,
                )

                if result.episode:
                    chapter_uuids.append(result.episode.uuid)
                n_nodes = len(result.nodes) if result.nodes else 0
                n_edges = len(result.edges) if result.edges else 0
                ch_entities += n_nodes
                ch_edges += n_edges
                logger.info("章节 '%s' 灌入完成: %d 实体, %d 关系", name, n_nodes, n_edges)
            except Exception as e:
                ch_failed.append({"name": name, "error": str(e)[:200]})
                logger.error("章节 '%s' 灌入失败: %s", name, e)

        return chapter_uuids, ch_entities, ch_edges, ch_failed

    batch_index = 0
    while batch_index < total_chapters:
        if is_graph_build_cancelled(story_id):
            cancelled = True
            if progress_callback:
                progress_callback(100, f"已中断，保留已灌入的 {completed_chapters} 章")
            break

        batch = valid_chapters[batch_index:batch_index + BATCH_SIZE]
        # 批量前的 episode_uuids 快照（用于跨章节实体链接）
        batch_prev_uuids = list(all_episode_uuids[-3:]) if all_episode_uuids else None

        tasks = [_ingest_single_chapter(ch, batch_prev_uuids) for ch in batch]
        results = await asyncio.gather(*tasks)

        for (uuids, ce, cg, cf) in results:
            all_episode_uuids.extend(uuids)
            total_entities += ce
            total_edges += cg
            failed_chunks += len(cf)
            failed_details.extend(cf)
            completed_chapters += 1

            if progress_callback:
                pct = 15 + int(80 * completed_chapters / total_chapters)
                progress_callback(pct, f"第{completed_chapters}/{total_chapters}章完成，累计{total_entities}实体/{total_edges}关系")

        batch_index += BATCH_SIZE

    return {
        "story_id": story_id,
        "chapters_ingested": len(all_episode_uuids),
        "total_entities": total_entities,
        "total_edges": total_edges,
        "failed_chunks": failed_chunks,
        "failed_details": failed_details[:20],
        "cancelled": cancelled,
        "episode_uuids": all_episode_uuids,
    }

# ─── 图谱检索 ────────────────────────────────────────

async def search_graph(
    story_id: int,
    query: str,
    num_results: int = 20,
) -> dict:
    """在小说知识图谱中检索。

    返回匹配的实体和关系，供预测服务使用。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"nodes": [], "edges": [], "episodes": []}

    group_id = f"story_{story_id}"

    try:
        # Graphiti 较新版本 search_ 不再接受 num_results 参数，改用 SearchConfig.limit。
        # 兼容写法：构造一个带 limit 的 SearchConfig 传入。
        # reranker 优先 cross_encoder（复用聊天模型，比默认 rrf 更准，MiroFish 同款）
        # + mmr 去重（避免结果全是同一主题的相似事实）。
        from graphiti_core.search.search_config import (
            EdgeReranker,
            EdgeSearchConfig,
            EdgeSearchMethod,
            NodeReranker,
            NodeSearchConfig,
            NodeSearchMethod,
            SearchConfig,
        )
        global _cross_encoder_available

        def _build_config(reranker_ok: bool) -> SearchConfig:
            reranker = EdgeReranker.cross_encoder if reranker_ok else EdgeReranker.rrf
            node_reranker = NodeReranker.cross_encoder if reranker_ok else NodeReranker.rrf
            edge_search = EdgeSearchConfig(
                search_methods=[EdgeSearchMethod.cosine_similarity, EdgeSearchMethod.bm25],
                reranker=reranker,
                mmr_lambda=0.6,
            )
            node_search = NodeSearchConfig(
                search_methods=[NodeSearchMethod.cosine_similarity, NodeSearchMethod.bm25],
                reranker=node_reranker,
                mmr_lambda=0.6,
            )
            return SearchConfig(limit=num_results, edge_config=edge_search, node_config=node_search)

        try:
            config = _build_config(_cross_encoder_available)
            results = await graphiti.search_(
                query=query,
                group_ids=[group_id],
                config=config,
            )
        except Exception as e:
            # 端点 /rerank 响应格式不兼容（如火山 glm-5.2 zip 长度错误）：
            # 降级 rrf 重试一次，并把标志置 False 避免后续每次都失败
            if _cross_encoder_available and ("rerank" in str(e).lower() or "zip" in str(e).lower()):
                _cross_encoder_available = False
                logger.warning("cross_encoder 检索失败，降级 rrf: %s", e)
                results = await graphiti.search_(
                    query=query,
                    group_ids=[group_id],
                    config=_build_config(False),
                )
            else:
                raise

        nodes = []
        for node in (results.nodes or []):
            node_data = {
                "uuid": node.uuid if hasattr(node, "uuid") else "",
                "name": node.name if hasattr(node, "name") else "",
                "labels": list(node.labels) if hasattr(node, "labels") and node.labels else [],
                "summary": node.summary if hasattr(node, "summary") else "",
            }
            # 如果是 Character 类型，提取属性
            if hasattr(node, "attributes") and node.attributes:
                node_data["attributes"] = node.attributes
            nodes.append(node_data)

        edges = []
        for edge in (results.edges or []):
            edge_data = {
                "uuid": edge.uuid if hasattr(edge, "uuid") else "",
                "name": edge.name if hasattr(edge, "name") else "",
                "source_node_uuid": edge.source_node_uuid if hasattr(edge, "source_node_uuid") else "",
                "target_node_uuid": edge.target_node_uuid if hasattr(edge, "target_node_uuid") else "",
                "fact": edge.fact if hasattr(edge, "fact") else "",
            }
            if hasattr(edge, "attributes") and edge.attributes:
                edge_data["attributes"] = edge.attributes
            edges.append(edge_data)

        episodes = []
        for ep in (results.episodes or []):
            episodes.append({
                "uuid": ep.uuid if hasattr(ep, "uuid") else "",
                "name": ep.name if hasattr(ep, "name") else "",
                "content": ep.content if hasattr(ep, "content") else "",
            })

        return {"nodes": nodes, "edges": edges, "episodes": episodes}

    except Exception as e:
        logger.error("图谱检索失败: %s", e)
        return {"nodes": [], "edges": [], "episodes": []}


async def merge_duplicate_entities(story_id: int) -> dict:
    """合并同名重复实体（全图跨章去重）。

    背景：Graphiti 增量灌入时，跨章同名实体因上下文窗口限制可能未被
    合并（如 3 个"卡佳"节点）。本函数直接按 name 归组合并：
    - 保留最早创建的节点（合并 attributes/summary）
    - 把其他节点的所有关系（含 MENTIONS）转移到保留节点（保留原关系类型）
    - 删除重复节点

    返回 {"merged": n, "removed": m}。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"merged": 0, "removed": 0}

    group_id = f"story_{story_id}"
    merged = 0
    removed = 0
    try:
        # 找出所有重名实体（按 name+标签集 分组，>1 的组需要合并）。
        # 同名但标签不同（如 Character vs Person）视为不同实体，不合并。
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid
            WITH n.name AS name, [l IN labels(n) WHERE l <> 'Entity'] AS type_labels,
                 collect(n) AS nodes
            WHERE size(nodes) > 1
            RETURN name, type_labels, [x IN nodes | x.uuid] AS uuids
            """,
            params={"gid": group_id},
        )
        for r in records.records:
            uuids = r.get("uuids") or []
            if len(uuids) < 2:
                continue
            keep_uuid = uuids[0]
            for dup_uuid in uuids[1:]:
                await _merge_one_duplicate(graphiti, keep_uuid, dup_uuid, group_id)
                removed += 1
            merged += 1
        if removed > 0:
            logger.info(
                "图谱实体合并 story=%s: %d 组重复, 删除 %d 个节点",
                story_id, merged, removed,
            )
        return {"merged": merged, "removed": removed}
    except Exception as e:
        logger.warning("图谱实体合并失败 story=%s: %s", story_id, e)
        return {"merged": 0, "removed": 0}


_ALIAS_GROUP_PROMPT = """你是小说人物识别专家。下面是一部小说的角色实体列表（名称+简短摘要）。

请识别出「指代同一人」的实体分组。典型情况：
- 真名 vs 称谓/视角词：如「涅朵奇卡」和「主角/叙述者/我」是同一人；「叶菲莫夫」和「继父」是同一人
- 全名 vs 简称：如「叶戈尔·叶菲莫夫」和「叶菲莫夫」
- 不同章节对同一角色的不同叫法

【参考线索】系统用向量相似度检测到以下实体对的经历文本高度相似
（注意：相似可能是同一人，也可能是关系密切的不同人，如父女/夫妻——
请结合摘要语义判断，不要因为相似就合并）：
{clues}

规则：
1. 只有**确定**是同一人的才分组，不确定的保持独立
2. 称谓型实体（主角/叙述者/继父/妈妈/父亲等）如果能明确对应某个真名实体，归入该真名；无法对应的保持独立
3. 不要过度合并：同名不同人（如两个「卡佳」是不同人）不要合并
4. 输出 JSON：{{"groups": [["实体名1", "实体名2"], ...]}}，每个分组至少 2 个名字，未分组的名字不出现

实体列表：
{entities}"""


# 称谓/视角词黑名单：这些名字优先被合并进真名，而不是保留
#（如「主角」应并入「涅朵奇卡」而非反过来）。
_ALIAS_WEAK_NAMES = (
    "主角", "叙述者", "讲述者", "旁白", "我", "继父", "母亲", "妈妈",
    "父亲", "爸爸", "养母", "养父", "爷爷", "奶奶", "外公", "外婆",
    "哥哥", "姐姐", "弟弟", "妹妹", "叔叔", "阿姨", "舅舅", "姑姑",
)


def _alias_name_priority(name: str) -> int:
    """别名归并的名字保留优先级：真名/全名 > 称谓/视角词。"""
    if name in _ALIAS_WEAK_NAMES:
        return 0
    # 全名（含·）或较长名优先；同等条件下更长的名字更可能是完整称呼
    if "·" in name or len(name) >= 4:
        return 2 + (1 if len(name) >= 6 else 0)
    return 1


async def merge_alias_entities(story_id: int) -> dict:
    """LLM 别名归并：把「指代同一人」的实体合并（真名 vs 称谓/视角词）。

    背景：第一人称小说中「主角/继父/妈妈」与「涅朵奇卡/叶菲莫夫/母亲」
    是同一人，但跨章提取时上下文窗口看不到真名，被建成独立实体。
    精确同名合并（merge_duplicate_entities）救不了——名字不同。
    这里用一次 LLM 调用让模型识别别名分组，然后复用关系转移合并。

    返回 {"groups": n, "removed": m}。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"groups": 0, "removed": 0}

    group_id = f"story_{story_id}"
    try:
        # 收集所有角色类实体（名字 + 摘要，给 LLM 判断用）
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid
              AND ('Character' IN labels(n) OR 'Person' IN labels(n))
            RETURN n.name AS name, n.summary AS summary, n.uuid AS uuid
            ORDER BY n.name
            """,
            params={"gid": group_id},
        )
        entity_list = []
        for r in records.records:
            name = r.get("name") or ""
            summary = (r.get("summary") or "").strip()
            entity_list.append({
                "name": name,
                "summary": summary,
                "uuid": r.get("uuid"),
            })
        if len(entity_list) < 2:
            return {"groups": 0, "removed": 0}

        # ── 向量粗筛：本地 bge-m3 对经历文本（summary）算相似度，
        #    输出「参考线索」注入 prompt（相似可能是同人，也可能是
        #    关系密切的不同人——交给 LLM 语义判断） ──
        clues = []
        try:
            from app.services.embedding_service import build_embedder_auto
            embedder = build_embedder_auto()
            texts = [
                f"{e['name']}：{e['summary'][:400]}" if e["summary"] else e["name"]
                for e in entity_list
            ]
            vectors = await embedder.create_batch(texts)
            import math
            for i in range(len(entity_list)):
                vi = vectors[i]
                if not vi or not entity_list[i]["summary"]:
                    continue
                for j in range(i + 1, len(entity_list)):
                    vj = vectors[j]
                    if not vj or not entity_list[j]["summary"]:
                        continue
                    dot = sum(a * b for a, b in zip(vi, vj))
                    norm_i = math.sqrt(sum(a * a for a in vi)) or 1.0
                    norm_j = math.sqrt(sum(a * a for a in vj)) or 1.0
                    sim = dot / (norm_i * norm_j)
                    if sim >= 0.80:
                        clues.append(f"- 「{entity_list[i]['name']}」↔「{entity_list[j]['name']}」（相似度 {sim:.2f}）")
        except Exception as e:
            logger.debug("别名归并向量粗筛失败(非致命): %s", e)

        entities_text = "\n".join(
            f"- {e['name']}：{e['summary'][:60]}" if e["summary"] else f"- {e['name']}"
            for e in entity_list
        )

        # 一次 LLM 调用识别别名分组（空响应重试 2 次 + 超时 120s：
        # 端点不稳时避免一次空响应就放弃）
        from app.services.text_model import TextModelConfig, complete_chat
        from app.services import llm_endpoint_service
        from app.core.database import SessionLocal
        from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind

        db = SessionLocal()
        try:
            ep = db.query(LLMEndpoint).filter(
                LLMEndpoint.is_active == True,
                LLMEndpoint.kind == LLMEndpointKind.text,
            ).first()
            if not ep:
                return {"groups": 0, "removed": 0}
            api_key = llm_endpoint_service.decode_api_key(ep)
            cfg = TextModelConfig(
                api_key=api_key, base_url=ep.base_url, model=ep.model,
                protocol=getattr(ep, "protocol", "openai"),
            )
        finally:
            db.close()

        raw = None
        for attempt in range(3):
            raw = await complete_chat(
                [
                    {"role": "system", "content": _ALIAS_GROUP_PROMPT.format(
                        entities=entities_text,
                        clues="\n".join(clues) if clues else "（无）",
                    )},
                    {"role": "user", "content": "请识别别名分组，输出 JSON。"},
                ],
                cfg, timeout=120, max_tokens=1024,
            )
            if raw:
                break
            logger.warning("别名归并 LLM 空响应，重试 %d/2", attempt + 1)
        if not raw:
            return {"groups": 0, "removed": 0}

        import json as _json
        text = raw.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            data = _json.loads(text)
        except _json.JSONDecodeError:
            match = re.search(r"\{[\s\S]*\}", text)
            if not match:
                return {"groups": 0, "removed": 0}
            data = _json.loads(match.group(0))

        groups = data.get("groups") or []
        name_to_uuid = {}
        for e in entity_list:
            name = e["name"]
            if name:
                name_to_uuid.setdefault(name, [])
                # 同名多节点：取第一个作为合并目标
                if not name_to_uuid[name]:
                    name_to_uuid[name].append(e["uuid"])

        # 组内选「最优名」作为保留目标（真名优先），其余合并进来

        removed = 0
        merged_groups = 0
        for group in groups:
            if not isinstance(group, list) or len(group) < 2:
                continue
            # 组内选「最优名」作为保留目标（真名优先），其余合并进来
            names_in_group = [n for n in group if n in name_to_uuid]
            if len(names_in_group) < 2:
                continue
            keep_name = max(names_in_group, key=_alias_name_priority)
            keep_uuid = name_to_uuid[keep_name][0]
            group_removed = 0
            for name in names_in_group:
                if name == keep_name:
                    continue
                for dup_uuid in name_to_uuid[name]:
                    if dup_uuid != keep_uuid:
                        await _merge_one_duplicate(graphiti, keep_uuid, dup_uuid, group_id)
                        group_removed += 1
            if group_removed > 0:
                merged_groups += 1
                removed += group_removed

        if removed > 0:
            logger.info(
                "别名归并 story=%s: %d 组, 删除 %d 个节点",
                story_id, merged_groups, removed,
            )
        return {"groups": merged_groups, "removed": removed}
    except Exception as e:
        logger.warning("别名归并失败 story=%s: %s", story_id, e, exc_info=True)
        return {"groups": 0, "removed": 0}


async def _merge_one_duplicate(graphiti, keep_uuid: str, dup_uuid: str, group_id: str) -> None:
    """把一个重复节点合并进保留节点（转移全部关系后删除）。"""
    # 1. 转移出边：读出 (类型, 目标uuid, 属性)，在保留节点上重建
    out_records = await graphiti.driver.execute_query(
        """
        MATCH (a:Entity {uuid: $dup})-[e]->(b:Entity)
        RETURN type(e) AS t, b.uuid AS target, properties(e) AS props
        """,
        params={"dup": dup_uuid},
    )
    for rec in out_records.records:
        t = rec.get("t") or "MENTIONS"
        target = rec.get("target")
        props = rec.get("props") or {}
        if not target:
            continue
        await graphiti.driver.execute_query(
            f"""
            MATCH (a:Entity {{uuid: $keep}}), (b:Entity {{uuid: $target}})
            MERGE (a)-[r:`{t}`]->(b)
            SET r = $props
            """,
            params={"keep": keep_uuid, "target": target, "props": props},
        )

    # 2. 转移入边：读出 (源uuid, 类型, 属性)，重建到保留节点
    in_records = await graphiti.driver.execute_query(
        """
        MATCH (a:Entity)-[e]->(b:Entity {uuid: $dup})
        RETURN a.uuid AS source, type(e) AS t, properties(e) AS props
        """,
        params={"dup": dup_uuid},
    )
    for rec in in_records.records:
        t = rec.get("t") or "MENTIONS"
        source = rec.get("source")
        props = rec.get("props") or {}
        if not source:
            continue
        await graphiti.driver.execute_query(
            f"""
            MATCH (a:Entity {{uuid: $source}}), (b:Entity {{uuid: $keep}})
            MERGE (a)-[r:`{t}`]->(b)
            SET r = $props
            """,
            params={"source": source, "keep": keep_uuid, "props": props},
        )

    # 3. 合并 summary/attributes（保留节点缺什么补什么）
    await graphiti.driver.execute_query(
        """
        MATCH (keep:Entity {uuid: $keep}), (dup:Entity {uuid: $dup})
        SET keep.summary = CASE
              WHEN keep.summary IS NULL OR keep.summary = '' THEN dup.summary
              ELSE keep.summary END
        """,
        params={"keep": keep_uuid, "dup": dup_uuid},
    )

    # 4. 删除重复节点
    await graphiti.driver.execute_query(
        "MATCH (n:Entity {uuid: $dup}) DETACH DELETE n",
        params={"dup": dup_uuid},
    )


async def get_all_characters(story_id: int) -> list[dict]:
    """获取小说中所有角色实体。"""
    results = await search_graph(story_id, "所有角色 人物", num_results=50)
    characters = []
    for node in results["nodes"]:
        labels = node.get("labels", [])
        if "Character" in labels or any("角色" in str(l) for l in labels):
            characters.append(node)
    return characters


async def get_character_relationships(story_id: int, character_name: str) -> list[dict]:
    """获取指定角色的所有关系。"""
    results = await search_graph(
        story_id,
        f"{character_name} 的关系和互动",
        num_results=20,
    )
    return results["edges"]


async def get_foreshadowing(story_id: int) -> list[dict]:
    """获取所有伏笔/悬念。"""
    results = await search_graph(story_id, "伏笔 悬念 预言 暗示", num_results=30)
    foreshadowing = []
    for node in results["nodes"]:
        labels = node.get("labels", [])
        if "Foreshadowing" in labels or any("伏笔" in str(l) for l in labels):
            foreshadowing.append(node)
    return foreshadowing


async def detect_foreshadowing_transitions(
    story_id: int,
    chapter_number: int | None = None,
) -> list[dict]:
    """Post-ingestion 对账：检测伏笔状态变化并持久化到 DB。

    对比 Neo4j 中 Foreshadowing 实体当前 status 与 DB 中最后一次记录的 status，
    若有变化则写入 foreshadowing_transitions 表。
    返回本次新增的转移记录列表。
    """
    from app.core.database import SessionLocal
    from app.models.foreshadowing import ForeshadowingTransition

    current = await get_foreshadowing(story_id)
    if not current:
        return []

    transitions: list[dict] = []
    db = SessionLocal()
    try:
        for item in current:
            uuid_val = item.get("uuid", "")
            if not uuid_val:
                continue
            attrs = item.get("attributes", {}) or {}
            current_status = attrs.get("status", "pending")
            summary = item.get("summary", "")

            # 查 DB 中该伏笔最后一次记录的状态
            last_log = (
                db.query(ForeshadowingTransition)
                .filter(
                    ForeshadowingTransition.story_id == story_id,
                    ForeshadowingTransition.foreshadowing_uuid == uuid_val,
                )
                .order_by(ForeshadowingTransition.created_at.desc())
                .first()
            )
            last_status = last_log.new_status if last_log else "none"

            if current_status != last_status:
                reason = _describe_transition(last_status, current_status, summary)
                record = ForeshadowingTransition(
                    story_id=story_id,
                    foreshadowing_uuid=uuid_val,
                    summary=summary,
                    old_status=last_status,
                    new_status=current_status,
                    triggered_by="llm_extraction",
                    chapter_number=chapter_number,
                    transition_reason=reason,
                )
                db.add(record)
                transitions.append({
                    "foreshadowing_uuid": uuid_val,
                    "summary": summary[:80],
                    "old_status": last_status,
                    "new_status": current_status,
                    "reason": reason,
                })

        if transitions:
            db.commit()
            logger.info("伏笔状态转移检测 story_id=%s: %d 条变化", story_id, len(transitions))
    except Exception as e:
        db.rollback()
        logger.error("伏笔状态对账失败: %s", e)
    finally:
        db.close()

    return transitions


def _describe_transition(old_status: str, new_status: str, summary: str) -> str:
    """生成状态转移的自然语言描述。"""
    if old_status == "none":
        return f"首次发现伏笔：{summary[:60]}"
    if old_status == "pending" and new_status == "paid_off":
        return f"伏笔已回收：{summary[:60]}"
    if old_status == "pending" and new_status == "dropped":
        return f"伏笔已废弃：{summary[:60]}"
    if old_status == "paid_off" and new_status == "pending":
        return f"伏笔重新激活：{summary[:60]}"
    return f"状态从 {old_status} 变为 {new_status}"


async def get_foreshadowing_transitions(story_id: int) -> list[dict]:
    """获取伏笔状态转移日志（从 DB）。"""
    from app.core.database import SessionLocal
    from app.models.foreshadowing import ForeshadowingTransition

    db = SessionLocal()
    try:
        rows = (
            db.query(ForeshadowingTransition)
            .filter(ForeshadowingTransition.story_id == story_id)
            .order_by(ForeshadowingTransition.created_at.asc())
            .all()
        )
        return [
            {
                "id": r.id,
                "foreshadowing_uuid": r.foreshadowing_uuid,
                "summary": r.summary,
                "old_status": r.old_status,
                "new_status": r.new_status,
                "triggered_by": r.triggered_by,
                "chapter_number": r.chapter_number,
                "transition_reason": r.transition_reason,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]
    finally:
        db.close()


async def set_foreshadowing_status_manual(
    story_id: int, foreshadowing_uuid: str, new_status: str,
) -> dict:
    """手动修改伏笔状态（作者自行判定）。"""
    from app.core.database import SessionLocal
    from app.models.foreshadowing import ForeshadowingTransition

    valid_statuses = {"pending", "paid_off", "dropped"}
    if new_status not in valid_statuses:
        raise BadRequest(f"无效状态：{new_status}，可选 {valid_statuses}")

    db = SessionLocal()
    try:
        last_log = (
            db.query(ForeshadowingTransition)
            .filter(
                ForeshadowingTransition.story_id == story_id,
                ForeshadowingTransition.foreshadowing_uuid == foreshadowing_uuid,
            )
            .order_by(ForeshadowingTransition.created_at.desc())
            .first()
        )
        old_status = last_log.new_status if last_log else "none"

        if old_status == new_status:
            return {"ok": True, "message": "状态未变化"}

        record = ForeshadowingTransition(
            story_id=story_id,
            foreshadowing_uuid=foreshadowing_uuid,
            summary="（手动修改）",
            old_status=old_status,
            new_status=new_status,
            triggered_by="manual",
            transition_reason="作者手动修改状态",
        )
        db.add(record)
        db.commit()
        logger.info("手动修改伏笔状态 story_id=%s uuid=%s: %s→%s", story_id, foreshadowing_uuid, old_status, new_status)
        return {"ok": True, "old_status": old_status, "new_status": new_status}
    except Exception as e:
        db.rollback()
        raise e
    finally:
        db.close()


# world_state 短时缓存：避免每条对话消息都触发 4 次 LLM 图谱检索
_world_state_cache: dict[int, tuple[float, dict]] = {}
_WORLD_STATE_TTL = 60.0  # 60 秒


async def get_story_world_state(story_id: int, *, use_cache: bool = True) -> dict:
    """获取小说完整世界状态（用于走向预测 / 对话记忆注入）。

    use_cache=True（默认）：60 秒内同故事复用缓存，避免重复 LLM 检索。
    """
    import time

    if use_cache:
        cached = _world_state_cache.get(story_id)
        if cached and time.monotonic() - cached[0] < _WORLD_STATE_TTL:
            return cached[1]

    # 多维度检索，拼出完整世界图景
    characters = await get_all_characters(story_id)
    foreshadowing = await get_foreshadowing(story_id)
    conflicts = await search_graph(story_id, "冲突 对抗 矛盾 危机", num_results=15)
    events = await search_graph(story_id, "关键事件 转折点 高潮", num_results=15)

    state = {
        "characters": characters,
        "foreshadowing": foreshadowing,
        "conflicts": conflicts["edges"],
        "recent_events": events["edges"],
    }
    _world_state_cache[story_id] = (time.monotonic(), state)
    return state


# ─── 动态本体生成 ────────────────────────────────────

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
- **禁止**：把所有关系都归为一种（如全用 RELATES_TO）——必须按上述语义选择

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

    # 确保包含 Character 类型（兜底）——Character 必须补全核心属性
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
    # Person 收所有自然人——"妈妈/父亲/地主"等称谓型角色即使没被归入具体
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
    # Organization 收无名组织、Character 是核心实体）——如果截断砍掉了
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
            LLMEndpoint.is_active == True,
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

    # 超时 120s + 空响应重试：动态本体 prompt 长，慢端点 60s 内常
    # ReadTimeout（曾导致动态本体反复降级到通用本体）
    raw = None
    for attempt in range(3):
        raw = await complete_chat(messages, cfg, timeout=120, max_tokens=4096)
        if raw:
            break
        logger.warning("动态本体 LLM 空响应，重试 %d/2", attempt + 1)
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
        import json as _json
        ontology = _json.loads(raw)
    except _json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            logger.warning("动态本体：LLM 输出无 JSON（前200字符: %s）", raw[:200])
            return None
        try:
            ontology = _json.loads(match.group(0))
        except _json.JSONDecodeError:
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

    extraction_instructions = ontology.get("extraction_instructions", NOVEL_EXTRACTION_INSTRUCTIONS)

    return {
        "entity_types": entity_types,
        "edge_types": edge_types,
        "edge_type_map": edge_type_map,
        "extraction_instructions": extraction_instructions,
    }
