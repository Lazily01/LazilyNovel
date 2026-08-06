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
    parallel_batch: int | None = None,
):
    """全量构建：所有章节灌入图谱。

    parallel_batch：每批并行章节数（1-8）。默认取配置（3）。
    用户可按 LLM 端点并发承受力调整——并发越高越快，但更容易触发 429 限流。
    """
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
    parallel_batch: int | None = None,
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
    return await _build_graph_for_chapters(story, [chapter], parallel_batch=parallel_batch)


@router.post("/stories/{story_id}/volumes/{volume_id}/build-graph")
async def build_graph_volume(
    story: Story = Depends(get_owned_story),
    volume_id: int = 0,
    db: Session = Depends(get_db),
    parallel_batch: int | None = None,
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
    return await _build_graph_for_chapters(story, chapters, parallel_batch=parallel_batch)


async def _build_graph_for_chapters(
    story: Story,
    chapters: list[Chapter],
    parallel_batch: int | None = None,
) -> dict:
    from app.services.task_manager import TaskManager, TaskStatus

    # 防双跑（原子）：同 story 已有 processing 的 build_graph 任务时不创建，
    # 返回进行中任务的 task_id 供前端接管进度轮询。
    tm = TaskManager()
    task_id = tm.create_task_if_not_running("build_graph", story.id)
    if task_id is None:
        existing = None
        for t in tm.list_tasks(task_type="build_graph", limit=20):
            if t.status == TaskStatus.PROCESSING and t.metadata.get("story_id") == story.id:
                existing = t
                break
        return {
            "task_id": existing.task_id if existing else None,
            "status": "conflict",
            "message": "该作品已有同步任务正在进行中，已接管其进度",
        }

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
                parallel_batch=parallel_batch,
            )
            total_entities = result.get("total_entities", 0)
            failed_chunks = result.get("failed_chunks", 0)
            failed_details = result.get("failed_details", [])
            chapters_ingested = result.get("chapters_ingested", 0)
            cancelled = result.get("cancelled", False)

            if cancelled:
                tm.complete_task(task_id, {
                    "story_id": story_id_val,
                    "total_entities": total_entities,
                    "total_edges": result.get("total_edges", 0),
                    "failed_chunks": failed_chunks,
                    "failed_details": failed_details,
                    "cancelled": True,
                })
                return

            if chapters_ingested == 0 and failed_chunks > 0:
                tm.fail_task(
                    task_id,
                    f"图谱构建失败：全部 {failed_chunks} 段灌入均失败，请检查 LLM 端点配置或提取模式",
                )
                return

            # ── 数据整理必须先于 complete_task：否则前端收到 completed 后
            #    刷新，拿到的是「合并前/对账前」的中间态数据（多个重名实体、
            #    伏笔状态未更新）。先整理完再报完成。 ──
            if chapters_ingested > 0:
                try:
                    last_ch_number = chapters[-1].chapter_number if chapters else None
                    transitions = await detect_foreshadowing_transitions(story_id_val, last_ch_number)
                    if transitions:
                        logger.info("伏笔状态转移 detected: %d 条", len(transitions))
                except Exception as e:
                    logger.warning("伏笔对账异常(非致命): %s", e)

            if chapters_ingested > 0:
                try:
                    from app.services.novel_graph_service import merge_duplicate_entities
                    merge_result = await merge_duplicate_entities(story_id_val)
                    if merge_result.get("removed"):
                        logger.info(
                            "全图实体合并完成 story=%s: 删除 %d 个重复节点",
                            story_id_val, merge_result["removed"],
                        )
                except Exception as e:
                    logger.warning("全图实体合并异常(非致命): %s", e)

            # ── 别名归并：第一人称小说「主角/继父/妈妈」与「涅朵奇卡/
            #    叶菲莫夫」是同一人但名字不同，精确同名合并救不了——
            #    用 LLM 识别别名分组后合并（MiroFish/Zep 都没做这个）。
            #    向量粗筛（本地 bge-m3）作为参考线索注入 prompt，
            #    让 LLM 参考「经历高度相似的对」做最终语义判断。 ──
            if chapters_ingested > 0:
                try:
                    from app.services.novel_graph_service import merge_alias_entities
                    alias_result = await merge_alias_entities(story_id_val)
                    if alias_result.get("removed"):
                        logger.info(
                            "别名归并完成 story=%s: %d 组, 删除 %d 个节点",
                            story_id_val, alias_result["groups"], alias_result["removed"],
                        )
                except Exception as e:
                    logger.warning("别名归并异常(非致命): %s", e)

            tm.complete_task(task_id, {
                "story_id": story_id_val,
                "total_entities": total_entities,
                "total_edges": result.get("total_edges", 0),
                "failed_chunks": failed_chunks,
                "failed_details": failed_details,
            })
        except Exception as e:
            tm.fail_task(task_id, str(e))

    import asyncio

    asyncio.create_task(_build_graph_bg())

    return {"task_id": task_id, "status": "processing", "message": "图谱构建任务已启动"}


@router.get("/stories/{story_id}/build-graph-active")
async def active_build_task(story: Story = Depends(get_owned_story)):
    """返回该作品进行中的图谱构建任务（若有）。

    前端刷新/切页后恢复进度轮询用：挂载时查一次，有 processing 任务
    则接管轮询，避免「同步跑着但用户看不到进度」。
    """
    from app.services.task_manager import TaskManager, TaskStatus

    tm = TaskManager()
    for t in tm.list_tasks(task_type="build_graph", limit=20):
        if (
            t.status == TaskStatus.PROCESSING
            and t.metadata.get("story_id") == story.id
        ):
            return {
                "task_id": t.task_id,
                "progress": t.progress,
                "message": t.message,
                "status": "processing",
            }
    return {"task_id": None, "status": "none"}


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
            RETURN labels(n) AS labels, count(DISTINCT n.name) AS cnt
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
            if "Character" in labels or "Person" in labels:
                char_count += cnt
            if "Foreshadowing" in labels:
                fore_count += cnt

        # 关系计数：优先统计 AI 抽取的业务边；旧数据如果只有章节提及边，
        # 用同章共现的去重数量作为可视化网络的降级统计。
        edge_records = await graphiti.driver.execute_query(
            """
            MATCH (a:Entity)-[e]->(b:Entity)
            WHERE a.group_id = $gid AND b.group_id = $gid AND type(e) <> 'MENTIONS'
            RETURN count(e) AS c
            """,
            params={"gid": group_id},
        )
        edge_count = 0
        for r in edge_records.records:
            edge_count = r.get("c") or 0
        if edge_count == 0:
            fallback_records = await graphiti.driver.execute_query(
                """
                MATCH (ep:Episodic)-[:MENTIONS]->(a:Entity),
                      (ep)-[:MENTIONS]->(b:Entity)
                WHERE ep.group_id = $gid
                  AND a.group_id = $gid
                  AND b.group_id = $gid
                  AND a.uuid < b.uuid
                WITH DISTINCT a, b
                RETURN count(*) AS c
                """,
                params={"gid": group_id},
            )
            for r in fallback_records.records:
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
    # 固定类型始终返回（可能为空数组）；动态本体生成的其他实际类型
    # （Artwork/PsychologicalTrait 等）动态追加为独立分类，不再全部
    # 塞进 Other——前端分类 tab 由返回的 keys 驱动。
    entity_types = ["Character", "Faction", "Location", "Item", "Foreshadowing", "Event"]
    known_entity_types = set(entity_types)

    # 动态发现图谱中实际存在的业务标签（排除通用 Entity）
    try:
        label_records = await graphiti.driver.execute_query(
            """
            MATCH (e:Entity)
            WHERE e.group_id = $gid
            UNWIND labels(e) AS lbl
            WITH lbl WHERE lbl <> 'Entity'
            RETURN lbl AS label, count(*) AS cnt
            ORDER BY cnt DESC
            """,
            params={"gid": group_id},
        )
        dynamic_types = [
            r.get("label")
            for r in label_records.records
            if r.get("label") and r.get("label") not in known_entity_types
        ]
    except Exception:
        dynamic_types = []
    all_types = entity_types + dynamic_types

    result: dict[str, list[dict]] = {}
    seen_names: set[str] = set()

    for entity_type in all_types:
        entities: list[dict] = []
        try:
            # 直接按 Entity 标签 + group_id 检索
            # 与 graph-status 一样直接按 Entity 标签读取，避免语义搜索漏项。
            # Person（称谓型角色/路人的兜底类型）并入 Character 返回，
            # 避免动态本体的 Person 落入「其他」导致角色数看起来变少。
            cypher = """
                MATCH (e:Entity)
                WHERE e.group_id = $gid
                  AND (
                    $type_name IN labels(e)
                    OR ($type_name = 'Character' AND 'Person' IN labels(e))
                  )
                RETURN e.name AS name, e.summary AS summary, e.uuid AS uuid,
                       e.attributes AS attributes, labels(e) AS labels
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

    # 图谱抽取偶尔会留下只有通用 :Entity 标签的节点。不能让这些节点
    # 只存在于关系边里，否则状态栏有实体、设定页却找不到它们。
    other_entities: list[dict] = []
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (e:Entity)
            WHERE e.group_id = $gid
            RETURN e.name AS name, e.summary AS summary, e.uuid AS uuid,
                   e.attributes AS attributes, labels(e) AS labels
            ORDER BY e.name
            LIMIT 200
            """,
            params={"gid": group_id},
        )
        for rec in records.records:
            name = rec.get("name", "") or ""
            labels = rec.get("labels") or []
            if not name or name in seen_names or any(label in known_entity_types for label in labels):
                continue
            # 动态类型已有独立分类，Other 只收无业务标签的裸实体
            if any(label in dynamic_types for label in labels):
                continue
            seen_names.add(name)
            other_entities.append({
                "uuid": rec.get("uuid", ""),
                "name": name,
                "labels": ["Other"],
                "summary": rec.get("summary", "") or "",
                "attributes": rec.get("attributes", {}) or {},
            })
    except Exception:
        pass
    result["Other"] = other_entities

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
            MATCH (a:Entity)-[e]->(b:Entity)
            WHERE a.group_id = $gid AND b.group_id = $gid AND type(e) <> 'MENTIONS'
            RETURN a.name AS source, b.name AS target,
                   labels(a) AS source_labels, labels(b) AS target_labels,
                   type(e) AS relation_type, e.fact AS fact,
                   e.episodes AS episodes,
                   e.invalid_at AS invalid_at,
                   e.attributes AS attributes
            ORDER BY relation_type, source, target
            LIMIT 200
            """,
            params={"gid": group_id},
        )
    except Exception as exc:
        logger.warning("读取图谱业务关系失败: %s", exc)
        return {"relationships": [], "total": 0, "source": "unavailable"}

    # episode UUID → 章节号（Episodic 节点名形如「第N章 <标题>」）
    episode_uuid_to_chapter: dict[str, int] = {}
    try:
        all_ep_uuids = {u for r in records.records for u in (r.get("episodes") or [])}
        if all_ep_uuids:
            ep_records = await graphiti.driver.execute_query(
                """
                MATCH (e:Episodic) WHERE e.uuid IN $uuids
                RETURN e.uuid AS uuid, e.name AS name
                """,
                params={"uuids": list(all_ep_uuids)},
            )
            for r in ep_records.records:
                m = re.match(r"^第(\d+)章", r.get("name") or "")
                if m:
                    episode_uuid_to_chapter[r.get("uuid")] = int(m.group(1))
    except Exception as exc:
        logger.warning("关系章节出处解析失败(非致命): %s", exc)

    relationships = []
    for r in records.records:
        episodes = r.get("episodes") or []
        chapters = sorted({
            episode_uuid_to_chapter[u]
            for u in episodes
            if u in episode_uuid_to_chapter
        })
        # 时间衰减：Graphiti 检测到矛盾事实时会把旧边标 invalid_at
        #（如「敌对→和解」）。失效边默认不展示（当前状态才是作者要看的），
        # 但保留 is_valid 标记备用。
        invalid_at = r.get("invalid_at")
        is_valid = invalid_at is None
        rel = {
            "source": r.get("source") or "",
            "target": r.get("target") or "",
            "relation_type": r.get("relation_type") or "",
            "fact": r.get("fact") or "",
            "source_type": _first_entity_label(r.get("source_labels")),
            "target_type": _first_entity_label(r.get("target_labels")),
            "mode": "direct",
            "chapters": chapters,
            "is_valid": is_valid,
        }
        attrs = r.get("attributes") or {}
        if isinstance(attrs, dict) and attrs.get("description"):
            rel["description"] = str(attrs["description"])[:200]
        relationships.append(rel)

    if relationships:
        return {"relationships": relationships, "total": len(relationships), "source": "direct"}

    # 旧图谱/低质量抽取模式经常只有 MENTIONS 边。把同一章节共同出现的
    # 实体做成可解释的弱关联，帮助作者从空白网络开始校对，而不是伪装成
    # AI 已经判断出的亲属、敌对或盟友关系。
    try:
        fallback_records = await graphiti.driver.execute_query(
            """
            MATCH (ep:Episodic)-[:MENTIONS]->(a:Entity),
                  (ep)-[:MENTIONS]->(b:Entity)
            WHERE ep.group_id = $gid
              AND a.group_id = $gid
              AND b.group_id = $gid
              AND a.uuid < b.uuid
            RETURN a.name AS source, b.name AS target,
                   labels(a) AS source_labels, labels(b) AS target_labels,
                   count(DISTINCT ep) AS chapter_count,
                   collect(DISTINCT ep.name)[0..5] AS chapters
            ORDER BY chapter_count DESC, source, target
            LIMIT 200
            """,
            params={"gid": group_id},
        )
    except Exception as exc:
        logger.warning("读取图谱共现关系失败: %s", exc)
        return {"relationships": [], "total": 0, "source": "unavailable"}

    for r in fallback_records.records:
        source = r.get("source") or ""
        target = r.get("target") or ""
        if not source or not target:
            continue
        # 共现分支的 chapters 是「第N章 <标题>」名，统一解析成数字数组
        raw_chapters = r.get("chapters") or []
        chapters = sorted({
            int(m.group(1))
            for name in raw_chapters
            if (m := re.match(r"^第(\d+)章", str(name)))
        })
        count = r.get("chapter_count") or len(chapters)
        chapter_text = "、".join(f"第{c}章" for c in chapters[:3])
        if len(chapters) > 3:
            chapter_text += "等"
        relationships.append({
            "source": source,
            "target": target,
            "relation_type": "同章共现",
            "fact": f"在 {chapter_text} 共同出现" if chapter_text else "在同一章节共同出现",
            "description": "这是根据章节共同出现生成的关联，不代表明确的人物关系。",
            "source_type": _first_entity_label(r.get("source_labels")),
            "target_type": _first_entity_label(r.get("target_labels")),
            "mode": "cooccurrence",
            "chapter_count": count,
            "chapters": chapters,
        })

    return {"relationships": relationships, "total": len(relationships), "source": "cooccurrence"}


def _first_entity_label(labels: object) -> str:
    """从 Neo4j labels 中取出业务类型，避免把通用 Entity 暴露给前端。"""
    if not isinstance(labels, list):
        return "Entity"
    for label in labels:
        if label != "Entity":
            return str(label)
    return "Entity"


@router.delete("/stories/{story_id}/graph-relationship")
async def delete_graph_relationship(
    story: Story = Depends(get_owned_story),
    source: str = "",
    target: str = "",
    relation_type: str = "",
    fact: str = "",
):
    """删除一条业务关系（作者校对时修正错误的 AI 关系）。

    按 source/target 定位两端实体，再按关系类型（+可选 fact 精确匹配）
    删除。删错可重新同步恢复。
    """
    from app.exceptions import BadRequest
    from app.services.novel_graph_service import get_graphiti

    if not source or not target:
        raise BadRequest("source 和 target 必填")
    graphiti = await get_graphiti()
    if graphiti is None:
        raise BadRequest("知识图谱服务不可用")

    group_id = f"story_{story.id}"
    try:
        params = {"gid": group_id, "source": source, "target": target}
        match_clause = ""
        if relation_type:
            match_clause += " AND type(e) = $rtype"
            params["rtype"] = relation_type
        if fact:
            match_clause += " AND e.fact = $fact"
            params["fact"] = fact

        result = await graphiti.driver.execute_query(
            f"""
            MATCH (a:Entity {{group_id: $gid, name: $source}})-[e]->(b:Entity {{group_id: $gid, name: $target}})
            WHERE type(e) <> 'MENTIONS'{match_clause}
            DETACH DELETE e
            RETURN count(e) AS deleted
            """,
            params=params,
        )
        deleted = 0
        for r in result.records:
            deleted = r.get("deleted") or 0
        return {"deleted": deleted, "ok": deleted > 0}
    except Exception as exc:
        logger.warning("删除图谱关系失败: %s", exc)
        from app.exceptions import UpstreamError
        raise UpstreamError(f"删除关系失败: {exc}") from exc


@router.get("/stories/{story_id}/entity/{entity_name}")
async def get_entity_detail(story: Story = Depends(get_owned_story), entity_name: str = ""):
    """获取实体的详细信息+所有关系+相关事件。"""
    if not entity_name:
        from app.exceptions import BadRequest
        raise BadRequest("entity_name 不能为空")

    from app.services.novel_graph_service import get_graphiti

    graphiti = await get_graphiti()
    entity_node = None
    relationships: list[dict] = []
    events: list[dict] = []
    if graphiti is not None:
        group_id = f"story_{story.id}"
        node_records = await graphiti.driver.execute_query(
            """
            MATCH (e:Entity)
            WHERE e.group_id = $gid AND toLower(e.name) = toLower($name)
            RETURN e.uuid AS uuid, e.name AS name, labels(e) AS labels,
                   e.summary AS summary, e.attributes AS attributes
            LIMIT 1
            """,
            params={"gid": group_id, "name": entity_name},
        )
        if node_records.records:
            row = node_records.records[0]
            entity_node = {
                "uuid": row.get("uuid") or "",
                "name": row.get("name") or entity_name,
                "labels": row.get("labels") or [],
                "summary": row.get("summary") or "",
                "attributes": row.get("attributes") or {},
            }

            relation_records = await graphiti.driver.execute_query(
                """
                MATCH (e:Entity)-[r]->(other:Entity)
                WHERE e.group_id = $gid AND other.group_id = $gid
                  AND toLower(e.name) = toLower($name)
                  AND type(r) <> 'MENTIONS'
                RETURN other.name AS target_name, labels(other) AS target_labels,
                       type(r) AS relation_type, r.fact AS fact,
                       r.attributes AS attributes
                UNION ALL
                MATCH (other:Entity)-[r]->(e:Entity)
                WHERE e.group_id = $gid AND other.group_id = $gid
                  AND toLower(e.name) = toLower($name)
                  AND type(r) <> 'MENTIONS'
                RETURN other.name AS target_name, labels(other) AS target_labels,
                       type(r) AS relation_type, r.fact AS fact,
                       r.attributes AS attributes
                LIMIT 50
                """,
                params={"gid": group_id, "name": entity_name},
            )
            for row in relation_records.records:
                attributes = row.get("attributes") or {}
                relationships.append({
                    "target_name": row.get("target_name") or "",
                    "target_type": _first_entity_label(row.get("target_labels")),
                    "relation_type": row.get("relation_type") or "",
                    "fact": row.get("fact") or "",
                    "description": attributes.get("description", "") if isinstance(attributes, dict) else "",
                    "mode": "direct",
                })

            if not relationships:
                cooccurrence_records = await graphiti.driver.execute_query(
                    """
                    MATCH (ep:Episodic)-[:MENTIONS]->(e:Entity),
                          (ep)-[:MENTIONS]->(other:Entity)
                    WHERE ep.group_id = $gid
                      AND e.group_id = $gid
                      AND other.group_id = $gid
                      AND toLower(e.name) = toLower($name)
                      AND other.name <> e.name
                    RETURN other.name AS target_name, labels(other) AS target_labels,
                           count(DISTINCT ep) AS chapter_count,
                           collect(DISTINCT ep.name)[0..5] AS chapters
                    ORDER BY chapter_count DESC, target_name
                    LIMIT 30
                    """,
                    params={"gid": group_id, "name": entity_name},
                )
                for row in cooccurrence_records.records:
                    chapters = [str(ch) for ch in (row.get("chapters") or []) if ch]
                    chapter_text = "、".join(chapters[:3])
                    if len(chapters) > 3:
                        chapter_text += "等"
                    relationships.append({
                        "target_name": row.get("target_name") or "",
                        "target_type": _first_entity_label(row.get("target_labels")),
                        "relation_type": "同章共现",
                        "fact": f"在 {chapter_text} 共同出现" if chapter_text else "在同一章节共同出现",
                        "description": "这是根据章节共同出现生成的关联，不代表明确的人物关系。",
                        "mode": "cooccurrence",
                        "chapter_count": row.get("chapter_count") or len(chapters),
                    })

            event_records = await graphiti.driver.execute_query(
                """
                MATCH (ep:Episodic)-[:MENTIONS]->(e:Entity),
                      (ep)-[:MENTIONS]->(event:Entity:Event)
                WHERE ep.group_id = $gid AND e.group_id = $gid
                  AND event.group_id = $gid
                  AND toLower(e.name) = toLower($name)
                RETURN DISTINCT event.name AS name, event.summary AS summary,
                       ep.name AS chapter
                ORDER BY chapter
                LIMIT 20
                """,
                params={"gid": group_id, "name": entity_name},
            )
            for row in event_records.records:
                events.append({
                    "name": row.get("name") or "",
                    "summary": row.get("summary") or "",
                    "chapter": row.get("chapter") or "",
                })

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


@router.get("/stories/{story_id}/graph-insight")
async def graph_insight(story: Story = Depends(get_owned_story)):
    """图洞察：节点度数（中心性）+ 关键实体。

    供 G6 关系网络前端使用：节点大小 = 度数（关系数），
    一眼看出谁是核心角色/枢纽实体。
    """
    from app.services.novel_graph_service import get_graphiti
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"degrees": {}, "top": []}

    group_id = f"story_{story.id}"
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (a:Entity)-[e]->(b:Entity)
            WHERE a.group_id = $gid AND b.group_id = $gid AND type(e) <> 'MENTIONS'
              AND e.invalid_at IS NULL
            UNWIND [a.name, b.name] AS name
            WITH name, count(*) AS degree
            RETURN name AS name, degree AS degree
            ORDER BY degree DESC
            """,
            params={"gid": group_id},
        )
        degrees = {}
        for r in records.records:
            name = r.get("name") or ""
            degree = r.get("degree") or 0
            if name:
                degrees[name] = degree
        top = [
            {"name": name, "degree": deg}
            for name, deg in sorted(degrees.items(), key=lambda x: -x[1])[:10]
        ]
        return {"degrees": degrees, "top": top}
    except Exception as exc:
        logger.warning("图洞察计算失败: %s", exc)
        return {"degrees": {}, "top": []}


@router.get("/stories/{story_id}/graph-path")
async def graph_path(
    story: Story = Depends(get_owned_story),
    source: str = "",
    target: str = "",
):
    """两人之间的最短关系链（Cypher shortestPath）。

    例：彼得 → 阿列克桑德拉 → 涅朵奇卡 → 叶菲莫夫。
    返回路径上的节点名 + 每条关系的事实。
    """
    from app.exceptions import BadRequest
    from app.services.novel_graph_service import get_graphiti
    if not source or not target:
        raise BadRequest("source 和 target 必填")

    graphiti = await get_graphiti()
    if graphiti is None:
        return {"found": False, "path": [], "edges": []}

    group_id = f"story_{story.id}"
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (a:Entity {group_id: $gid, name: $source}),
                  (b:Entity {group_id: $gid, name: $target})
            MATCH p = shortestPath((a)-[*..8]-(b))
            WHERE ALL(r IN relationships(p) WHERE type(r) <> 'MENTIONS')
            RETURN [n IN nodes(p) | n.name] AS names,
                   [r IN relationships(p) | {type: type(r), fact: r.fact}] AS rels
            LIMIT 3
            """,
            params={"gid": group_id, "source": source, "target": target},
        )
        for r in records.records:
            names = r.get("names") or []
            rels = r.get("rels") or []
            return {
                "found": bool(names),
                "path": names,
                "edges": [
                    {
                        "type": rel.get("type", ""),
                        "fact": (rel.get("fact") or "")[:200],
                    }
                    for rel in rels
                ],
            }
        return {"found": False, "path": [], "edges": []}
    except Exception as exc:
        logger.warning("关系链查询失败: %s", exc)
        return {"found": False, "path": [], "edges": []}
