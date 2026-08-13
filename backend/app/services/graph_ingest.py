"""图谱灌入：分章灌入知识图谱 + 构建中断机制。

从 novel_graph_service.py 拆出。负责把小说章节批量灌入 Graphiti，
支持并行批次、进度回调、用户中断。
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Callable

from app.core.config import settings
from app.core.logging import get_logger
from app.exceptions import BadRequest
from app.services.graphiti_client import get_graphiti
from app.services.graph_ontology import (
    NOVEL_EDGE_TYPE_MAP,
    NOVEL_EDGE_TYPES,
    NOVEL_ENTITY_TYPES,
    NOVEL_EXTRACTION_INSTRUCTIONS,
    ForeshadowingEntity,
    ForeshadowedByEdge,
)

logger = get_logger("services.novel_graph")

# 伏笔提取固定指令：动态本体可能不覆盖伏笔，这里无条件追加，
# 保证每次构建都有伏笔提取能力（伏笔是产品核心承诺）。
_FORESHADOWING_EXTRACTION_NOTES = """
## 伏笔提取规则（必须执行，与实体类型无关）
- 识别本章埋下的伏笔、悬念、预言、未回收的暗示：人物身份之谜、物品来历、
  事件前兆、未说明的动机等，提取为 Foreshadowing 实体。
- 每条伏笔的 content 写清"埋设了什么 + 暗示了什么"，一句话概括。
- status 一律填 pending（后续章节回收时由状态检测更新为 paid_off/dropped）。
- 同一伏笔在前几章已提取过、本章只是继续铺垫时，更新其 content 补充新线索，status 保持 pending。
"""

_EXTRACTION_QUALITY_GUARD = """
【最终质量约束】
- 只提取故事世界中真实出场、行动、说话或持续影响剧情的角色；阅读材料、课堂举例、
  作家、历史人物、神话/戏剧/小说人物不要作为 Character。
- 只出现一次且没有明确姓名的背景描述（如穿制服的人、漂亮的女士、高大的绅士、老人）不要提取。
- 角色名称必须是正文中的姓名或稳定称谓，禁止把完整事实句、动作、职业描述扩写成角色名。
"""


async def _light_add_episode(
    graphiti,
    *,
    name: str,
    episode_body: str,
    source_description: str,
    reference_time: datetime,
    group_id: str,
    previous_episodes: list | None,
    entity_types: dict,
    edge_types: dict,
    edge_type_map: dict,
    custom_extraction_instructions: str,
):
    """Run one extraction pass and persist it without Graphiti's LLM dedup chain.

    Graphiti's default add_episode performs semantic retrieval plus LLM resolution
    for nodes and every edge, then asks the model once per entity for attributes and
    summaries. That is useful for a general-purpose memory feed, but too expensive
    for the initial import of a novel. Exact-name consolidation runs after import.
    """
    from graphiti_core.nodes import EpisodeType, EpisodicNode
    from graphiti_core.utils.bulk_utils import add_nodes_and_edges_bulk
    from graphiti_core.utils.maintenance.edge_operations import (
        build_episodic_edges,
        extract_edges,
    )
    from graphiti_core.utils.maintenance.node_operations import extract_nodes

    episode = EpisodicNode(
        name=name,
        group_id=group_id,
        labels=[],
        source=EpisodeType.text,
        content=episode_body,
        source_description=source_description,
        created_at=reference_time,
        valid_at=reference_time,
    )
    previous_episodes = previous_episodes or []
    clients = graphiti.clients

    extracted_nodes, node_episode_index_map = await extract_nodes(
        clients,
        episode,
        previous_episodes,
        entity_types,
        None,
        custom_extraction_instructions,
    )
    # 动态本体有时会放大模型的自由发挥（Item、MusicalInstrument 等），
    # 这些类型没有对应的设定面板和检索逻辑，首轮导入应直接过滤。
    allowed_labels = set(NOVEL_ENTITY_TYPES)
    nodes = []
    kept_uuids: set[str] = set()
    for node in extracted_nodes:
        business_labels = [label for label in node.labels if label != "Entity"]
        if not any(label in allowed_labels for label in business_labels):
            continue
        node.labels = ["Entity"] + [
            label for label in business_labels if label in allowed_labels
        ]
        nodes.append(node)
        kept_uuids.add(node.uuid)
    node_episode_index_map = {
        uuid: indices
        for uuid, indices in node_episode_index_map.items()
        if uuid in kept_uuids
    }
    uuid_map = {node.uuid: node.uuid for node in nodes}

    extracted_edges = await extract_edges(
        clients,
        episode,
        nodes,
        previous_episodes,
        edge_type_map,
        group_id,
        edge_types,
        custom_extraction_instructions,
    )
    edges = []
    seen_edges: set[tuple[str, str, str, str]] = set()
    for edge in extracted_edges:
        edge.source_node_uuid = uuid_map.get(edge.source_node_uuid, edge.source_node_uuid)
        edge.target_node_uuid = uuid_map.get(edge.target_node_uuid, edge.target_node_uuid)
        source = next((n for n in nodes if n.uuid == edge.source_node_uuid), None)
        target = next((n for n in nodes if n.uuid == edge.target_node_uuid), None)
        if source is None or target is None:
            continue
        source_type = next((label for label in source.labels if label != "Entity"), "Entity")
        target_type = next((label for label in target.labels if label != "Entity"), "Entity")
        valid_types = edge_type_map.get((source_type, target_type), [])
        if edge.name not in valid_types:
            # Some compatible endpoints ignore the edge type constraint and emit
            # RELATES_TO for every pair. Re-map only when the signature has one
            # unambiguous business relation; otherwise discard the invalid edge.
            if len(valid_types) != 1:
                continue
            edge.name = valid_types[0]
        key = (edge.source_node_uuid, edge.target_node_uuid, edge.name, edge.fact.strip())
        if key not in seen_edges:
            seen_edges.add(key)
            edges.append(edge)

    # 补属性/摘要提取：extract_nodes 只抽实体骨架，不生成属性与摘要。
    # 不补的话角色 attributes 全空（对比 8-07 完整 add_episode 版本质量严重下降）。
    # 这里复用 Graphiti 现成的 extract_attributes_from_nodes，为每个实体
    # 调一次 LLM 提取属性（性格/动机/现状等），并生成摘要。
    from graphiti_core.utils.maintenance.node_operations import (
        extract_attributes_from_nodes,
    )

    try:
        nodes = await extract_attributes_from_nodes(
            clients,
            nodes,
            episode,
            previous_episodes,
            entity_types,
        )
    except Exception as e:
        # 属性提取是质量增强，失败不应拖垮整章灌入——降级保留骨架实体。
        logger.warning("属性/摘要提取失败（保留实体骨架）: %s", e, exc_info=True)

    # 确保每个节点有最小可用的 summary / attributes（属性提取失败时的兜底）。
    for node in nodes:
        node.summary = node.summary or node.name
        if node.attributes is None:
            node.attributes = {}

    episodic_edges = build_episodic_edges(
        nodes, episode.uuid, reference_time, node_episode_index_map
    )
    episode.entity_edges = [edge.uuid for edge in edges]
    await add_nodes_and_edges_bulk(
        graphiti.driver,
        [episode],
        episodic_edges,
        nodes,
        edges,
        graphiti.embedder,
    )
    return episode, nodes, edges


# ─── 构建中断机制（per-build，M31）────────────────────
# 取消标志按 build_id 隔离：新构建启动不再清除旧构建的取消信号，
# 避免并发构建时新构建的初始化把旧构建的取消误清掉。
_cancel_flags: dict[str, bool] = {}   # build_id -> cancelled
_active_builds: dict[int, str] = {}   # story_id -> 当前活跃 build_id


def cancel_graph_build(story_id: int) -> None:
    """标记某故事当前活跃的图谱构建为已取消。"""
    build_id = _active_builds.get(story_id)
    if build_id is not None:
        _cancel_flags[build_id] = True


def _is_build_cancelled(build_id: str) -> bool:
    """检查本次构建是否已被取消。"""
    return _cancel_flags.get(build_id, False)


def _register_build(story_id: int) -> str:
    """注册一次新构建，返回唯一 build_id（per-build 取消隔离）。"""
    build_id = f"build_{uuid.uuid4().hex[:12]}"
    _active_builds[story_id] = build_id
    return build_id


def _unregister_build(story_id: int, build_id: str) -> None:
    """注销构建：仅当仍是活跃构建时移除，并清理其取消标志。"""
    if _active_builds.get(story_id) == build_id:
        _active_builds.pop(story_id, None)
    _cancel_flags.pop(build_id, None)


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
    progress_callback: (progress_0_100, message) -> 进度回调
    parallel_batch: 每批并行章节数（1-8），默认 settings.graph_parallel_batch
    返回灌入统计。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("知识图谱服务不可用，请确认 Neo4j 已启动")

    # per-build 取消标志（M31）：新 build_id 天然无取消标志，无需 clear；
    # 也不会误清并发旧构建的取消信号。
    build_id = _register_build(story_id)

    # ── 根据小说类型自动生成本体，失败则降级到通用本体 ──
    entity_types = NOVEL_ENTITY_TYPES
    edge_types = NOVEL_EDGE_TYPES
    edge_type_map = NOVEL_EDGE_TYPE_MAP
    extraction_instructions = NOVEL_EXTRACTION_INSTRUCTIONS

    if genre or era or description:
        try:
            # 动态本体是可选的 LLM 长调用，给前端明确阶段提示。
            if _is_build_cancelled(build_id):
                logger.info("动态本体生成前检测到中断，跳过本体生成")
            else:
                from app.services.dynamic_ontology import _generate_dynamic_ontology

                if progress_callback:
                    progress_callback(7, "正在根据作品类型生成提取规则…")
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

    # 伏笔强制注入：动态本体可能不含 Foreshadowing 类型（历史上导致
    # 图谱里伏笔实体为 0），这里无论默认还是动态本体都保证存在。
    entity_types = dict(entity_types)
    if "Foreshadowing" not in entity_types:
        entity_types["Foreshadowing"] = ForeshadowingEntity
        logger.info("动态本体缺少 Foreshadowing 类型，已补入")

    # 伏笔关联边同样补入：动态本体的 edge_type_map 可能不含
    # (Character|Event) → Foreshadowing 的 FORESHADOWED_BY 映射，
    # 缺失会导致伏笔实体能提取但关联不上角色/事件。
    edge_type_map = dict(edge_type_map)
    if "FORESHADOWED_BY" not in edge_types:
        edge_types["FORESHADOWED_BY"] = ForeshadowedByEdge
    edge_type_map.setdefault(("Character", "Foreshadowing"), ["FORESHADOWED_BY"])
    edge_type_map.setdefault(("Event", "Foreshadowing"), ["FORESHADOWED_BY"])

    # Dynamic ontology instructions are model-generated; append a fixed guard
    # so provider-specific prompts cannot weaken the novel-world boundary.
    extraction_instructions = f"{extraction_instructions}\n{_EXTRACTION_QUALITY_GUARD}"
    if "伏笔提取规则" not in extraction_instructions:
        extraction_instructions = f"{extraction_instructions}\n{_FORESHADOWING_EXTRACTION_NOTES}"

    group_id = f"story_{story_id}"
    total_entities = 0
    total_edges = 0
    failed_chunks = 0
    failed_details: list[dict] = []
    all_episode_uuids: list[str] = []
    completed_chapters = 0
    ingested_chapters = 0
    cancelled = False  # 是否被用户中断

    from app.utils.text_chunking import split_text_into_chunks

    # 过滤有效章节并预分段（IO 操作前置，避免并行时重复计算）
    # 自序/前言/后记不灌入图谱（自序提到的人名如但丁不是小说角色，
    # 且 Graphiti 处理空抽取结果会报 "not enough values to unpack" 崩溃）
    PREFACE_KEYWORDS = ("自序", "序言", "前言", "后记", "后序", "译本序", "跋", "再版自序")
    skipped_prefaces = 0
    valid_chapters = []
    for ch in chapters:
        content = ch.get("content", "")
        if not content.strip():
            continue
        title = ch.get("title", f"第{ch.get('index', 0) + 1}章")
        if any(kw in title for kw in PREFACE_KEYWORDS):
            skipped_prefaces += 1
            logger.info("跳过自序/前言章节: %s", title)
            continue
        content_chunks = split_text_into_chunks(content, chunk_size=4000, overlap=300)
        if not content_chunks:
            continue
        valid_chapters.append({
            "index": ch.get("index", 0),
            "title": title,
            "chunks": content_chunks,
        })
    if skipped_prefaces:
        logger.info("跳过 %d 个自序/前言章节", skipped_prefaces)

    total_chapters = len(valid_chapters)
    if total_chapters == 0:
        _unregister_build(story_id, build_id)
        return {
            "story_id": story_id,
            "chapters_ingested": 0,
            "chunks_ingested": 0,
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
            if _is_build_cancelled(build_id):
                return chapter_uuids, ch_entities, ch_edges, ch_failed  # 中断：返回已灌入的部分
            chunk_suffix = f"（第{chunk_idx + 1}/{len(ch['chunks'])}段）" if len(ch["chunks"]) > 1 else ""
            name = f"第{idx + 1}章 {title}{chunk_suffix}"

            if progress_callback:
                chapter_fraction = chunk_idx / len(ch["chunks"])
                pct = 15 + int(
                    75 * (completed_chapters + chapter_fraction) / total_chapters
                )
                progress_callback(
                    pct,
                    f"正在提取第{completed_chapters + 1}/{total_chapters}章，"
                    f"第{chunk_idx + 1}/{len(ch['chunks'])}段…",
                )

            try:
                # 上下文窗口：10段（原3段对大长篇严重不足，导致同名实体无法跨章合并）
                context_uuids = (chapter_uuids + (prev_episode_uuids or []))[-10:] or None
                # 质量优先：恢复 8-07 使用的 Graphiti 完整灌入流程。
                # 完整流程会做历史实体检索、节点消歧、关系消歧和属性提取；
                # 轻量路径跳过这些步骤，虽然更快，但长篇人物和称谓会明显漂移。
                from graphiti_core.nodes import EpisodeType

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
                logger.error("章节 '%s' 灌入失败: %s", name, e, exc_info=True)

        return chapter_uuids, ch_entities, ch_edges, ch_failed

    batch_index = 0
    while batch_index < total_chapters:
        if _is_build_cancelled(build_id):
            cancelled = True
            if progress_callback:
                progress_callback(100, f"已中断，保留已灌入的 {completed_chapters} 章")
            break

        batch = valid_chapters[batch_index:batch_index + BATCH_SIZE]
        # 批量前的 episode_uuids 快照（用于跨章节实体链接）。默认串行时，
        # 这里能把最近 10 段上下文连续传下去；显式提高并行度会牺牲同批上下文。
        batch_prev_uuids = list(all_episode_uuids[-10:]) if all_episode_uuids else None

        tasks = [_ingest_single_chapter(ch, batch_prev_uuids) for ch in batch]
        results = await asyncio.gather(*tasks)

        for (uuids, ce, cg, cf) in results:
            all_episode_uuids.extend(uuids)
            total_entities += ce
            total_edges += cg
            failed_chunks += len(cf)
            failed_details.extend(cf)
            completed_chapters += 1
            if uuids:
                ingested_chapters += 1

            if progress_callback:
                pct = 15 + int(80 * completed_chapters / total_chapters)
                progress_callback(pct, f"第{completed_chapters}/{total_chapters}章完成，累计{total_entities}实体/{total_edges}关系")

        batch_index += BATCH_SIZE

    _unregister_build(story_id, build_id)
    return {
        "story_id": story_id,
        "chapters_ingested": ingested_chapters,
        "chunks_ingested": len(all_episode_uuids),
        "total_entities": total_entities,
        "total_edges": total_edges,
        "failed_chunks": failed_chunks,
        "failed_details": failed_details[:20],
        "cancelled": cancelled,
        "episode_uuids": all_episode_uuids,
    }
