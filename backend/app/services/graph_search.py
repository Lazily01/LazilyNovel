"""图谱检索：语义搜索 + 实体查询 + 伏笔管理 + 世界状态。

从 novel_graph_service.py 拆出。提供图谱检索的统一入口，
供 agent 工具、分析服务、对话记忆等使用。
"""
from __future__ import annotations

from app.core.logging import get_logger
from app.exceptions import BadRequest
from app.services.graphiti_client import (
    get_graphiti,
    is_cross_encoder_available,
    set_cross_encoder_available,
)

logger = get_logger("services.novel_graph")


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
            config = _build_config(is_cross_encoder_available())
            results = await graphiti.search_(
                query=query,
                group_ids=[group_id],
                config=config,
            )
        except Exception as e:
            # reranker 失败降级 rrf：不仅 /rerank 响应格式不兼容，
            # 推理模型拒绝 logprobs/logit_bias 参数（400）也会触发。
            # 命中即降级重试一次，并把标志置 False 避免后续每次都失败。
            err = str(e).lower()
            reranker_failure = any(
                kw in err
                for kw in ("rerank", "zip", "logprobs", "top_logprobs", "logit_bias", "does not support", "n > 1")
            )
            if is_cross_encoder_available() and reranker_failure:
                set_cross_encoder_available(False)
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


# ─── 实体查询 ────────────────────────────────────────

async def get_all_characters(story_id: int) -> list[dict]:
    """获取全部角色实体；设定页不能依赖向量检索的 top-k 结果。"""
    graphiti = await get_graphiti()
    if graphiti is None:
        return []
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid
              AND ('Character' IN labels(n) OR 'Person' IN labels(n))
            RETURN n.uuid AS uuid, n.name AS name, n.summary AS summary,
                   labels(n) AS labels, n.attributes AS attributes
            ORDER BY n.name
            """,
            params={"gid": f"story_{story_id}"},
        )
        return [
            {
                "uuid": row.get("uuid") or "",
                "name": row.get("name") or "",
                "summary": row.get("summary") or "",
                "labels": row.get("labels") or [],
                "attributes": row.get("attributes"),
            }
            for row in records.records
            if row.get("name")
        ]
    except Exception as exc:
        logger.warning("读取全部角色失败 story_id=%s: %s", story_id, exc)
        return []


async def get_character_relationships(story_id: int, character_name: str) -> list[dict]:
    """获取指定角色的所有关系。"""
    results = await search_graph(
        story_id,
        f"{character_name} 的关系和互动",
        num_results=20,
    )
    return results["edges"]


async def get_foreshadowing(story_id: int) -> list[dict]:
    """获取所有伏笔实体；精确 Cypher 查询，不依赖向量检索 top-k。

    Graphiti 把属性提取结果展平存为节点顶层属性（status/content/
    related_characters），这里按顶层读取并组装回 attributes 结构，
    保持与下游 list_foreshadowing 路由 / 前端的消费契约不变。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return []
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid AND 'Foreshadowing' IN labels(n)
            RETURN n.uuid AS uuid, n.name AS name, n.summary AS summary,
                   labels(n) AS labels,
                   n.status AS status, n.content AS content,
                   n.related_characters AS related_characters
            ORDER BY n.name
            """,
            params={"gid": f"story_{story_id}"},
        )
        result = []
        for row in records.records:
            if not row.get("uuid"):
                continue
            attributes = {}
            for key in ("status", "content", "related_characters"):
                value = row.get(key)
                if value is not None:
                    attributes[key] = value
            result.append(
                {
                    "uuid": row.get("uuid") or "",
                    "name": row.get("name") or "",
                    "summary": row.get("summary") or "",
                    "labels": row.get("labels") or [],
                    "attributes": attributes,
                }
            )
        return result
    except Exception as exc:
        logger.warning("读取全部伏笔失败 story_id=%s: %s", story_id, exc)
        return []


# ─── 伏笔状态管理 ────────────────────────────────────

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

        # 同步更新 Neo4j 中的实体属性，防止下次 detect_foreshadowing_transitions
        # 对比 DB 和 Neo4j 状态不一致又自动改回去
        try:
            graphiti = await get_graphiti()
            if graphiti is not None:
                group_id = f"story_{story_id}"
                # Graphiti 把属性提取结果展平存为顶层属性，status 在 e.status
                # （不是嵌套的 e.attributes），直接 SET 顶层字段。
                await graphiti.driver.execute_query(
                    """
                    MATCH (e:Entity) WHERE e.group_id = $gid AND e.uuid = $uuid
                    SET e.status = $status
                    """,
                    params={"gid": group_id, "uuid": foreshadowing_uuid, "status": new_status},
                )
        except Exception as exc:
            logger.warning("Neo4j 伏笔状态同步失败(非致命): %s", exc)

        # 清除世界状态缓存
        invalidate_world_state_cache(story_id)

        logger.info("手动修改伏笔状态 story_id=%s uuid=%s: %s->%s", story_id, foreshadowing_uuid, old_status, new_status)
        return {"ok": True, "old_status": old_status, "new_status": new_status}
    except Exception as e:
        db.rollback()
        raise e
    finally:
        db.close()


# ─── 世界状态（带缓存） ──────────────────────────────

# world_state 短时缓存：避免每条对话消息都触发 4 次 LLM 图谱检索
_world_state_cache: dict[int, tuple[float, dict]] = {}
_WORLD_STATE_TTL = 60.0  # 60 秒


def invalidate_world_state_cache(story_id: int | None = None) -> None:
    """清除世界状态缓存。图谱构建/合并后必须调用，否则 60 秒内读到旧数据。"""
    if story_id is not None:
        _world_state_cache.pop(story_id, None)
    else:
        _world_state_cache.clear()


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
