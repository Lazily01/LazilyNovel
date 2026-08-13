"""知识图谱子路由：构建、检索、实体管理。

从 prediction.py 拆分出，只负责图谱 CRUD，不涉及预测/推演/访谈。
Cypher 查询逻辑已下沉到 app.services.graph_query。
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
    EntityUpdateIn,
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
    merge_duplicate_entities,
    search_graph,
    set_foreshadowing_status_manual,
)
from app.services.graph_merge import (
    consolidate_edges,
    consolidate_entity_summaries,
    merge_deterministic_alias_entities,
    prune_low_signal_characters,
)
from app.services.graph_query import (
    delete_entity as svc_delete_entity,
    delete_graph_relationship as svc_delete_relationship,
    get_entity_detail as svc_get_entity_detail,
    get_graph_insight as svc_get_graph_insight,
    get_graph_path as svc_get_graph_path,
    get_graph_status as svc_get_graph_status,
    list_entities_by_type as svc_list_entities,
    list_graph_relationships as svc_list_relationships,
    reset_graph as svc_reset_graph,
    update_entity as svc_update_entity,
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
    用户可按 LLM 端点并发承受力调整--并发越高越快，但更容易触发 429 限流。
    """
    chapters = (
        db.query(Chapter)
        .filter(Chapter.story_id == story.id)
        .order_by(Chapter.chapter_number)
        .all()
    )
    # M1：全量构建也要把 parallel_batch 传下去（单章/按卷都已传，
    # 全量漏传会退回默认 3，用户调大的并发参数不生效）
    return await _build_graph_for_chapters(story, chapters, parallel_batch=parallel_batch)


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

    from app.utils.chapter_truncate import prepare_graph_chapters
    chapters_data = prepare_graph_chapters(chapters_data)
    logger.info(
        "图谱构建 story_id=%s chapters=%d chars=%d",
        story.id,
        len(chapters_data),
        sum(len(ch["content"]) for ch in chapters_data),
    )

    story_id_val = story.id
    genre = story.genre or ""
    era = story.era or ""
    description = story.description or ""

    async def _build_graph_bg():
        try:
            last_progress = 0

            def on_progress(progress: int, message: str):
                nonlocal last_progress
                # 多章并行时不同章节会交错回调；任务进度必须单调递增，
                # 否则前端会看到 55% 又退回 50%，误以为同步卡住。
                last_progress = max(last_progress, min(99, progress))
                tm.update_task(
                    task_id,
                    status=TaskStatus.PROCESSING,
                    progress=last_progress,
                    message=message,
                )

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
                first_error = ""
                if failed_details:
                    first_error = str(failed_details[0].get("error") or "").strip()
                error_suffix = f"；首个错误：{first_error}" if first_error else ""
                tm.fail_task(
                    task_id,
                    f"图谱构建失败：全部 {failed_chunks} 段灌入均失败"
                    f"{error_suffix}",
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
                    merge_result = await merge_duplicate_entities(story_id_val)
                    if merge_result.get("removed"):
                        logger.info(
                            "全图实体合并完成 story=%s: 删除 %d 个重复节点",
                            story_id_val, merge_result["removed"],
                        )
                except Exception as e:
                    logger.warning("全图实体合并异常(非致命): %s", e)

            # 精确同名合并后再做一次确定性别名归并。只处理全名/简称、职业
            # 前缀和明确亲属称谓，不发额外模型请求，避免同步被别名判断拖住。
            if chapters_ingested > 0:
                try:
                    alias_result = await merge_deterministic_alias_entities(story_id_val)
                    if alias_result.get("removed"):
                        logger.info(
                            "角色别名归并完成 story=%s: %d 组, 删除 %d 个节点",
                            story_id_val,
                            alias_result.get("groups", 0),
                            alias_result.get("removed", 0),
                        )
                except Exception as e:
                    logger.warning("角色别名归并异常(非致命): %s", e)

            if chapters_ingested > 0:
                try:
                    prune_result = await prune_low_signal_characters(story_id_val)
                    if prune_result.get("removed"):
                        logger.info(
                            "低信号角色清洗完成 story=%s: 删除 %d 个节点",
                            story_id_val, prune_result["removed"],
                        )
                except Exception as e:
                    logger.warning("低信号角色清洗异常(非致命): %s", e)

            # ── 摘要合并概括：Graphiti 默认拼接 edge facts（不调 LLM），
            #    导致 summary 变成事实流水账。灌完后用 LLM 合成简洁角色简介。 ──
            if chapters_ingested > 0:
                try:
                    cons_result = await consolidate_entity_summaries(story_id_val)
                    if cons_result.get("consolidated"):
                        logger.info(
                            "摘要合并完成 story=%s: %d 个角色已概括",
                            story_id_val, cons_result["consolidated"],
                        )
                except Exception as e:
                    logger.warning("摘要合并异常(非致命): %s", e)

            # ── 边合并 + 类型修正：Graphiti 每章增量建边不查重（许三观->许玉兰 24 条边），
            #    LLM 还无视 prompt 类型规则全用 RELATES_TO。合并重复边 + 按 target 类型重标。 ──
            if chapters_ingested > 0:
                try:
                    edge_result = await consolidate_edges(story_id_val)
                    if edge_result.get("merged") or edge_result.get("retyped"):
                        logger.info(
                            "边整理完成 story=%s: 合并 %d 组, 重标 %d 条",
                            story_id_val, edge_result.get("merged", 0), edge_result.get("retyped", 0),
                        )
                except Exception as e:
                    logger.warning("边整理异常(非致命): %s", e)

            # 清除世界状态缓存：图谱刚更新，旧缓存必须失效
            try:
                from app.services.graph_search import invalidate_world_state_cache
                invalidate_world_state_cache(story_id_val)
            except Exception:
                pass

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
    """图谱构建状态（轻量）：是否已构建 + 实体计数 + 已同步章节号。"""
    return await svc_get_graph_status(story.id)


@router.get("/stories/{story_id}/entities")
async def list_entities_by_type(story: Story = Depends(get_owned_story)):
    """按类型列出图谱中所有实体，用于设定面板。"""
    return await svc_list_entities(story.id)


@router.get("/stories/{story_id}/graph-relationships")
async def list_graph_relationships(story: Story = Depends(get_owned_story)):
    """列出图谱中所有业务关系（排除 MENTIONS 内部边），用于设定面板。"""
    return await svc_list_relationships(story.id)


@router.delete("/stories/{story_id}/graph-relationship")
async def delete_graph_relationship(
    story: Story = Depends(get_owned_story),
    source: str = "",
    target: str = "",
    relation_type: str = "",
    fact: str = "",
):
    """删除一条业务关系（作者校对时修正错误的 AI 关系）。"""
    from app.exceptions import BadRequest

    if not source or not target:
        raise BadRequest("source 和 target 必填")
    return await svc_delete_relationship(story.id, source, target, relation_type, fact)


@router.get("/stories/{story_id}/entity/{entity_name}")
async def get_entity_detail(story: Story = Depends(get_owned_story), entity_name: str = ""):
    """获取实体的详细信息+所有关系+相关事件。"""
    if not entity_name:
        from app.exceptions import BadRequest
        raise BadRequest("entity_name 不能为空")
    return await svc_get_entity_detail(story.id, entity_name)


@router.delete("/stories/{story_id}/entity/{entity_name}")
async def delete_entity(
    story: Story = Depends(get_owned_story),
    entity_name: str = "",
):
    """删除一个实体节点（作者纠错：删除错误抽取的角色/物品等）。"""
    from app.exceptions import BadRequest

    if not entity_name:
        raise BadRequest("entity_name 不能为空")
    return await svc_delete_entity(story.id, entity_name)


@router.patch("/stories/{story_id}/entity/{entity_name}")
async def update_entity(
    payload: EntityUpdateIn,
    story: Story = Depends(get_owned_story),
    entity_name: str = "",
):
    """修正实体名称/摘要（作者纠错）。"""
    from app.exceptions import BadRequest

    if not entity_name:
        raise BadRequest("entity_name 不能为空")
    return await svc_update_entity(
        story.id, entity_name, name=payload.name, summary=payload.summary
    )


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
    from app.services.graph_ingest import cancel_graph_build
    cancel_graph_build(story.id)
    return {"ok": True, "message": "已发送取消信号，当前章节处理完后停止"}


@router.post("/stories/{story_id}/reset-graph")
async def reset_graph(story: Story = Depends(get_owned_story)):
    """重置图谱构建状态，允许重新构建。"""
    await svc_reset_graph(story.id)
    return {"ok": True, "message": "图谱状态已重置，可以重新构建"}


@router.get("/stories/{story_id}/graph-insight")
async def graph_insight(story: Story = Depends(get_owned_story)):
    """图洞察：节点度数（中心性）+ 关键实体。

    供 G6 关系网络前端使用：节点大小 = 度数（关系数），
    一眼看出谁是核心角色/枢纽实体。
    """
    return await svc_get_graph_insight(story.id)


@router.get("/stories/{story_id}/graph-path")
async def graph_path(
    story: Story = Depends(get_owned_story),
    source: str = "",
    target: str = "",
):
    """两人之间的最短关系链（Cypher shortestPath）。

    例：彼得 -> 阿列克桑德拉 -> 涅朵奇卡 -> 叶菲莫夫。
    返回路径上的节点名 + 每条关系的事实。
    """
    from app.exceptions import BadRequest

    if not source or not target:
        raise BadRequest("source 和 target 必填")
    return await svc_get_graph_path(story.id, source, target)
