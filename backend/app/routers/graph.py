"""知识图谱子路由：构建、检索、实体管理。

从 prediction.py 拆分出，只负责图谱 CRUD，不涉及预测/推演/访谈。
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deps import get_current_user, get_db, get_owned_story
from app.models.chapter import Chapter
from app.models.story import Story
from app.schemas.graph import (
    ForeshadowingStatusIn,
    GraphSearchIn,
    InsightForgeIn,
)
from app.services.novel_graph_service import (
    detect_foreshadowing_transitions,
    get_all_characters,
    get_foreshadowing,
    get_foreshadowing_transitions,
    ingest_chapters,
    search_graph,
    set_foreshadowing_status_manual,
)

from ._prediction_helpers import require_content

logger = get_logger("routers.graph")

router = APIRouter(prefix="/api", tags=["graph"], dependencies=[Depends(get_current_user)])


# ─── 图谱构建 ──────────────────────────────────────────


@router.post("/stories/{story_id}/build-graph")
async def build_graph(
    story: Story = Depends(get_owned_story),
    db: Session = Depends(get_db),
):
    """全量构建：所有章节灌入图谱。"""
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    return await _build_graph_for_chapters(story, chapters)


@router.post("/stories/{story_id}/chapters/{chapter_id}/build-graph")
async def build_graph_chapter(
    story: Story = Depends(get_owned_story),
    chapter_id: int = 0,
    db: Session = Depends(get_db),
):
    """增量构建：只灌入指定章节。新写一章后单独灌入，不用全量重跑。"""
    chapter = (
        db.query(Chapter)
        .filter(Chapter.id == chapter_id, Chapter.story_id == story.id)
        .first()
    )
    if not chapter:
        from app.exceptions import BadRequest
        raise BadRequest("章节不存在")
    return await _build_graph_for_chapters(story, [chapter])


@router.post("/stories/{story_id}/volumes/{volume_id}/build-graph")
async def build_graph_volume(
    story: Story = Depends(get_owned_story),
    volume_id: int = 0,
    db: Session = Depends(get_db),
):
    """按卷构建：只灌入指定卷下的所有章节。

    适合"写完一卷想复盘"的场景，比全量快、比单章全。
    """
    from app.exceptions import BadRequest
    from app.models.story import Volume

    volume = (
        db.query(Volume)
        .filter(Volume.id == volume_id, Volume.story_id == story.id)
        .first()
    )
    if not volume:
        raise BadRequest("卷不存在")
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id, Chapter.volume_id == volume_id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    if not chapters:
        raise BadRequest("该卷下没有章节")
    return await _build_graph_for_chapters(story, chapters)


async def _build_graph_for_chapters(story: Story, chapters: list[Chapter]) -> dict:
    chapters_data = [
        {
            "index": ch.chapter_number - 1,
            "title": ch.title or f"第{ch.chapter_number}章",
            "content": re.sub(r"<[^>]+>", "\n", ch.novel_content or "").strip(),
        }
        for ch in chapters
        if ch.novel_content
    ]
    require_content(chapters_data, "章节内容为空")

    from app.utils.chapter_truncate import smart_truncate_graph
    chapters_data = smart_truncate_graph(chapters_data)
    logger.info("图谱构建 story_id=%s chapters=%d", story.id, len(chapters_data))

    from app.services.task_manager import TaskManager, TaskStatus

    tm = TaskManager()
    task_id = tm.create_task(task_type="build_graph", metadata={"story_id": story.id})

    story_id_val = story.id
    genre = story.genre or ""
    era = story.era or ""
    description = story.description or ""

    async def _build_graph_bg():
        try:
            def on_progress(progress: int, message: str):
                tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=progress, message=message)

            on_progress(5, "正在初始化…")
            result = await ingest_chapters(
                story_id_val, chapters_data,
                genre=genre, era=era, description=description,
                progress_callback=on_progress,
            )
            total_entities = result.get("total_entities", 0)
            failed_chunks = result.get("failed_chunks", 0)
            chapters_ingested = result.get("chapters_ingested", 0)
            cancelled = result.get("cancelled", False)

            if cancelled:
                tm.complete_task(task_id, {
                    "story_id": story_id_val,
                    "total_entities": total_entities,
                    "total_edges": result.get("total_edges", 0),
                    "failed_chunks": failed_chunks,
                    "cancelled": True,
                })
                return

            if chapters_ingested == 0 and failed_chunks > 0:
                tm.fail_task(
                    task_id,
                    f"图谱构建失败：全部 {failed_chunks} 段灌入均失败，请检查 LLM 端点配置或提取模式",
                )
                return

            tm.complete_task(task_id, {
                "story_id": story_id_val,
                "total_entities": total_entities,
                "total_edges": result.get("total_edges", 0),
                "failed_chunks": failed_chunks,
            })

            # ── 伏笔状态对账：检测增量灌入引起的状态转移 ──
            if chapters_ingested > 0:
                try:
                    last_ch_number = chapters[-1].chapter_number if chapters else None
                    transitions = await detect_foreshadowing_transitions(story_id_val, last_ch_number)
                    if transitions:
                        logger.info("伏笔状态转移 detected: %d 条", len(transitions))
                except Exception as e:
                    logger.warning("伏笔对账异常(非致命): %s", e)
        except Exception as e:
            tm.fail_task(task_id, str(e))

    import asyncio

    asyncio.create_task(_build_graph_bg())

    return {"task_id": task_id, "status": "processing", "message": "图谱构建任务已启动"}


# ─── 实体查询 ──────────────────────────────────────────


@router.get("/stories/{story_id}/graph-characters")
async def list_characters(story: Story = Depends(get_owned_story)):
    """获取图谱中的角色列表（来自 Neo4j）。与故事级角色设定不同。"""
    characters = await get_all_characters(story.id)
    return {"characters": characters}


@router.get("/stories/{story_id}/graph-status")
async def graph_status(story: Story = Depends(get_owned_story)):
    """图谱构建状态（轻量）：是否已构建 + 实体计数 + 已同步章节号。

    用于 UI 状态条显示「✅ 图谱已构建（X 角色 / Y 伏笔）」或「⚠️ 未构建」。

    实现：直接走 Cypher 数节点，不用 search_graph（向量检索受 embedding
    模型质量影响，可能在图谱已构建时返回空导致 false negative）。
    """
    try:
        from app.services.novel_graph_service import get_graphiti
        graphiti = await get_graphiti()
        if graphiti is None:
            return {
                "built": False,
                "character_count": 0,
                "foreshadowing_count": 0,
                "total_entities": 0,
                "edge_count": 0,
                "synced_chapter_numbers": [],
            }

        group_id = f"story_{story.id}"
        # 一次 Cypher 拿到分类计数
        records = await graphiti.driver.execute_query(
            """
            MATCH (n) WHERE n.group_id = $gid AND 'Entity' IN labels(n)
            RETURN labels(n) AS labels, count(*) AS cnt
            """,
            params={"gid": group_id},
        )
        char_count = 0
        fore_count = 0
        total = 0
        for r in records.records:
            labels = r.get("labels") or []
            cnt = r.get("cnt", 0)
            total += cnt
            if "Character" in labels:
                char_count += cnt
            if "Foreshadowing" in labels:
                fore_count += cnt

        # 关系计数（业务边，排除 MENTIONS 内部边）
        edge_records = await graphiti.driver.execute_query(
            """
            MATCH (a)-[e]->(b)
            WHERE a.group_id = $gid AND type(e) <> 'MENTIONS'
            RETURN count(e) AS c
            """,
            params={"gid": group_id},
        )
        edge_count = 0
        for r in edge_records.records:
            edge_count = r.get("c") or 0

        # 已同步章节号：Episodic 节点名形如「第N章 <标题>」，解析出 N
        synced_chapter_numbers: list[int] = []
        try:
            ep_records = await graphiti.driver.execute_query(
                """
                MATCH (e:Episodic) WHERE e.group_id = $gid
                RETURN e.name AS name
                """,
                params={"gid": group_id},
            )
            for r in ep_records.records:
                name = r.get("name") or ""
                m = re.match(r"^第(\d+)章", name)
                if m:
                    synced_chapter_numbers.append(int(m.group(1)))
        except Exception as e:
            logger.warning("章节同步号解析失败(非致命): %s", e)
        synced_chapter_numbers = sorted(set(synced_chapter_numbers))

        return {
            "built": total > 0,
            "character_count": char_count,
            "foreshadowing_count": fore_count,
            "total_entities": total,
            "edge_count": edge_count,
            "synced_chapter_numbers": synced_chapter_numbers,
        }
    except Exception:
        # Neo4j 没起 / 图谱未初始化 → 视为未构建
        return {
            "built": False,
            "character_count": 0,
            "foreshadowing_count": 0,
            "total_entities": 0,
            "edge_count": 0,
            "synced_chapter_numbers": [],
        }


@router.get("/stories/{story_id}/entities")
async def list_entities_by_type(story: Story = Depends(get_owned_story)):
    """按类型列出图谱中所有实体，用于设定面板。

    Graphiti 把实体全部存为 :Entity 标签，类型通过 :Community 节点区分。
    这里直接用 Cypher 遍历 Community→Entity 关系，不走语义搜索。
    """
    from app.services.novel_graph_service import get_graphiti
    graphiti = await get_graphiti()
    if graphiti is None:
        return {}

    group_id = f"story_{story.id}"
    entity_types = ["Character", "Faction", "Location", "Item", "Foreshadowing", "Event"]

    result: dict[str, list[dict]] = {}
    seen_names: set[str] = set()

    for entity_type in entity_types:
        entities: list[dict] = []
        try:
            # 直接按 Entity 标签 + group_id 检索
            # graph-status 通过这个方式准确拿到了 25 角色 / 13 伏笔 / 81 实体
            cypher = """
                MATCH (e:Entity)
                WHERE e.group_id = $gid
                  AND $type_name IN labels(e)
                RETURN e.name AS name, e.summary AS summary, e.uuid AS uuid,
                       e.attributes AS attributes
                LIMIT 50
            """
            records = await graphiti.driver.execute_query(
                cypher,
                params={"gid": group_id, "type_name": entity_type},
            )
            for rec in records.records:
                name = rec.get("name", "") or ""
                if not name or name in seen_names:
                    continue
                seen_names.add(name)
                entities.append({
                    "uuid": rec.get("uuid", ""),
                    "name": name,
                    "labels": [entity_type],
                    "summary": rec.get("summary", "") or "",
                    "attributes": rec.get("attributes", {}) or {},
                })
        except Exception:
            pass
        result[entity_type] = entities

    return result


@router.get("/stories/{story_id}/graph-relationships")
async def list_graph_relationships(story: Story = Depends(get_owned_story)):
    """列出图谱中所有业务关系（排除 MENTIONS 内部边），用于设定面板。

    返回 [{source, target, relation_type, fact}]，按关系类型分组计数。
    """
    from app.services.novel_graph_service import get_graphiti
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"relationships": [], "total": 0}

    group_id = f"story_{story.id}"
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (a)-[e]->(b)
            WHERE a.group_id = $gid AND type(e) <> 'MENTIONS'
            RETURN a.name AS source, b.name AS target,
                   type(e) AS relation_type, e.fact AS fact,
                   e.attributes AS attributes
            ORDER BY relation_type, source
            LIMIT 200
            """,
            params={"gid": group_id},
        )
    except Exception:
        return {"relationships": [], "total": 0}

    relationships = []
    for r in records.records:
        rel = {
            "source": r.get("source") or "",
            "target": r.get("target") or "",
            "relation_type": r.get("relation_type") or "",
            "fact": r.get("fact") or "",
        }
        attrs = r.get("attributes") or {}
        if isinstance(attrs, dict) and attrs.get("description"):
            rel["description"] = str(attrs["description"])[:200]
        relationships.append(rel)

    return {"relationships": relationships, "total": len(relationships)}


@router.get("/stories/{story_id}/entity/{entity_name}")
async def get_entity_detail(story: Story = Depends(get_owned_story), entity_name: str = ""):
    """获取实体的详细信息+所有关系+相关事件。"""
    if not entity_name:
        from app.exceptions import BadRequest
        raise BadRequest("entity_name 不能为空")

    from app.services.novel_graph_service import get_character_relationships

    search_result = await search_graph(story.id, entity_name, num_results=15)
    entity_node = None
    for node in search_result.get("nodes", []):
        if node.get("name", "").lower() == entity_name.lower():
            entity_node = node
            break
    if not entity_node and search_result.get("nodes"):
        entity_node = search_result["nodes"][0]

    relationships = await get_character_relationships(story.id, entity_name)
    events_search = await search_graph(story.id, f"{entity_name} 事件 经历", num_results=10)
    events = [e.get("fact", "") for e in events_search.get("edges", []) if e.get("fact")]

    return {
        "entity": entity_node,
        "relationships": relationships,
        "events": events[:15],
        "total_relationships": len(relationships),
        "total_events": len(events),
    }


# ─── 图谱检索 ──────────────────────────────────────────


@router.post("/stories/{story_id}/graph-search")
async def graph_search(payload: GraphSearchIn, story: Story = Depends(get_owned_story)):
    return await search_graph(story.id, payload.query)


@router.get("/stories/{story_id}/foreshadowing")
async def list_foreshadowing(story: Story = Depends(get_owned_story)):
    """伏笔列表（含对账后的状态转移日志）。"""
    foreshadowing = await get_foreshadowing(story.id)
    transitions = await get_foreshadowing_transitions(story.id)
    # 将转移日志按 uuid 分组附加到对应伏笔上
    trans_map: dict[str, list] = {}
    for t in transitions:
        trans_map.setdefault(t["foreshadowing_uuid"], []).append(t)
    for item in foreshadowing:
        item["transitions"] = trans_map.get(item.get("uuid", ""), [])
        item["latest_status"] = item.get("attributes", {}).get("status", "pending")
    return {"foreshadowing": foreshadowing, "transitions": transitions}


@router.get("/stories/{story_id}/foreshadowing/transitions")
async def list_foreshadowing_transitions(story: Story = Depends(get_owned_story)):
    """伏笔状态转移日志。"""
    transitions = await get_foreshadowing_transitions(story.id)
    return {"transitions": transitions}


@router.put("/stories/{story_id}/foreshadowing/{foreshadowing_uuid}/status")
async def update_foreshadowing_status(
    payload: ForeshadowingStatusIn,
    story: Story = Depends(get_owned_story),
    foreshadowing_uuid: str = "",
):
    """手动修改伏笔状态（作者判定）。"""
    return await set_foreshadowing_status_manual(story.id, foreshadowing_uuid, payload.status)


@router.post("/stories/{story_id}/insight-forge")
async def insight_forge_endpoint(
    payload: InsightForgeIn,
    story: Story = Depends(get_owned_story),
):
    """深度洞察检索：自动分解子问题 + 多维度检索 + 合并。"""
    from app.services.insight_forge import insight_forge

    result = await insight_forge(story.id, payload.query, context=payload.context)
    return {
        "query": result.query,
        "sub_queries": result.sub_queries,
        "all_facts": result.all_facts,
        "all_entities": result.all_entities,
        "total_facts": result.total_facts,
        "total_entities": result.total_entities,
        "total_relationships": result.total_relationships,
        "text": result.to_text(),
    }


@router.post("/stories/{story_id}/panorama-search")
async def panorama_search_endpoint(
    payload: GraphSearchIn,
    story: Story = Depends(get_owned_story),
):
    """广度搜索：获取全貌视图。"""
    from app.services.insight_forge import panorama_search

    return await panorama_search(story.id, payload.query)


# ─── 图谱管理 ──────────────────────────────────────────


@router.post("/stories/{story_id}/cancel-graph-build")
async def cancel_graph_build_endpoint(story: Story = Depends(get_owned_story)):
    """中断正在进行的图谱构建任务。已灌入的章节会保留。"""
    from app.services.novel_graph_service import cancel_graph_build
    cancel_graph_build(story.id)
    return {"ok": True, "message": "已发送取消信号，当前章节处理完后停止"}


@router.post("/stories/{story_id}/reset-graph")
async def reset_graph(story: Story = Depends(get_owned_story)):
    """重置图谱构建状态，允许重新构建。"""
    try:
        from app.services.novel_graph_service import get_graphiti

        graphiti = await get_graphiti()
        if graphiti is not None:
            group_id = f"story_{story.id}"
            await graphiti.delete_group(group_id)
    except Exception as e:
        logger.warning("图谱清理失败: %s", e)

    return {"ok": True, "message": "图谱状态已重置，可以重新构建"}
