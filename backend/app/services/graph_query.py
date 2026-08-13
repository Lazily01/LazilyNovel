"""图谱直接查询：基于 Cypher 的实体/关系/路径查询。

从 routers/graph.py 下沉的 Cypher 业务逻辑。router 层只做参数校验 + 调用
这些函数，不再直接操作 graphiti.driver。
"""
from __future__ import annotations

import json
import re

from app.core.logging import get_logger
from app.services.graphiti_client import get_graphiti

logger = get_logger("services.graph_query")


def _parse_attrs(raw: object) -> dict:
    """Graphiti 把 attributes 存成 JSON 字符串，解析成 dict（后端统一解析，前端不用各处 parse）。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


def _first_entity_label(labels: object) -> str:
    """从 Neo4j labels 中取出业务类型，避免把通用 Entity 暴露给前端。"""
    if not isinstance(labels, list):
        return "Entity"
    for label in labels:
        if label != "Entity":
            return str(label)
    return "Entity"


def _parse_chapter_num(name: str) -> int | None:
    """从 Episodic 节点名（如「第3章 <标题>」）解析章节号。"""
    m = re.match(r"^第(\d+)章", str(name or ""))
    return int(m.group(1)) if m else None


async def get_graph_status(story_id: int) -> dict:
    """图谱构建状态（轻量）：是否已构建 + 实体计数 + 已同步章节号。

    直接走 Cypher 数节点，不用 search_graph（向量检索受 embedding
    模型质量影响，可能在图谱已构建时返回空导致 false negative）。
    """
    empty = {
        "built": False,
        "character_count": 0,
        "foreshadowing_count": 0,
        "total_entities": 0,
        "edge_count": 0,
        "synced_chapter_numbers": [],
    }
    try:
        graphiti = await get_graphiti()
        if graphiti is None:
            return empty

        group_id = f"story_{story_id}"
        # 一次 Cypher 拿到分类计数
        records = await graphiti.driver.execute_query(
            """
            MATCH (n) WHERE n.group_id = $gid AND 'Entity' IN labels(n)
            RETURN count(DISTINCT n) AS total,
                   count(DISTINCT CASE WHEN 'Character' IN labels(n)
                                      OR 'Person' IN labels(n) THEN n END) AS characters,
                   count(DISTINCT CASE WHEN 'Foreshadowing' IN labels(n) THEN n END) AS foreshadowing
            """,
            params={"gid": group_id},
        )
        row = records.records[0] if records.records else {}
        total = row.get("total", 0) or 0
        char_count = row.get("characters", 0) or 0
        fore_count = row.get("foreshadowing", 0) or 0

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
                num = _parse_chapter_num(r.get("name") or "")
                if num is not None:
                    synced_chapter_numbers.append(num)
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
        return empty


async def list_entities_by_type(story_id: int) -> dict[str, list[dict]]:
    """按类型列出图谱中所有实体（学习 MiroFish：从内容中长出分类，不预设固定列表）。

    一次 Cypher 拿到所有 Entity 节点 + labels，按实际 label 分组。
    Person 折叠进 Character。只返回有实体的类型 -- 空类型不出现。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return {}

    group_id = f"story_{story_id}"

    # 一次查询拿到所有实体节点
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (e:Entity)
            WHERE e.group_id = $gid
            RETURN e.name AS name, e.summary AS summary, e.uuid AS uuid,
                   e.attributes AS attributes, labels(e) AS labels
            ORDER BY e.name
            LIMIT 500
            """,
            params={"gid": group_id},
        )
    except Exception as exc:
        logger.warning("读取实体列表失败: %s", exc)
        return {}

    result: dict[str, list[dict]] = {}
    seen_names: set[str] = set()

    for rec in records.records:
        name = rec.get("name", "") or ""
        if not name or name in seen_names:
            continue
        labels = rec.get("labels") or []
        if not isinstance(labels, list):
            labels = []

        # 取第一个业务 label（排除通用 Entity）
        business_labels = [str(label) for label in labels if label != "Entity"]
        if not business_labels:
            # 裸 Entity 节点（无类型标签）= 抽取失败/噪声，跳过（学 MiroFish filter_defined_entities）
            continue
        elif "Person" in business_labels and "Character" not in business_labels:
            # Person 折叠进 Character
            type_key = "Character"
        else:
            type_key = business_labels[0]

        seen_names.add(name)
        result.setdefault(type_key, []).append({
            "uuid": rec.get("uuid", ""),
            "name": name,
            "labels": [type_key],
            "summary": rec.get("summary", "") or "",
            "attributes": _parse_attrs(rec.get("attributes")),
        })

    # 按实体数量降序排列
    result = dict(sorted(result.items(), key=lambda kv: -len(kv[1])))

    return result


async def list_graph_relationships(story_id: int) -> dict:
    """列出图谱中所有业务关系（排除 MENTIONS 内部边），用于设定面板。"""
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"relationships": [], "total": 0}

    group_id = f"story_{story_id}"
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

    # episode UUID -> 章节号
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
                num = _parse_chapter_num(r.get("name") or "")
                if num is not None:
                    episode_uuid_to_chapter[r.get("uuid")] = num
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
        attrs = _parse_attrs(r.get("attributes"))
        if isinstance(attrs, dict) and attrs.get("description"):
            rel["description"] = str(attrs["description"])[:200]
        relationships.append(rel)

    if relationships:
        return {"relationships": relationships, "total": len(relationships), "source": "direct"}

    # 旧图谱/低质量抽取模式经常只有 MENTIONS 边，用共现降级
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
        raw_chapters = r.get("chapters") or []
        chapters = sorted({
            num for name in raw_chapters
            if (num := _parse_chapter_num(str(name))) is not None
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


async def delete_graph_relationship(
    story_id: int,
    source: str,
    target: str,
    relation_type: str = "",
    fact: str = "",
) -> dict:
    """删除一条业务关系（作者校对时修正错误的 AI 关系）。"""
    graphiti = await get_graphiti()
    if graphiti is None:
        from app.exceptions import BadRequest
        raise BadRequest("知识图谱服务不可用")

    group_id = f"story_{story_id}"
    try:
        params: dict = {"gid": group_id, "source": source, "target": target}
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


async def delete_entity(story_id: int, entity_name: str) -> dict:
    """删除一个实体节点及其所有关系（作者纠错：删除错误抽取的角色/物品等）。"""
    graphiti = await get_graphiti()
    if graphiti is None:
        from app.exceptions import BadRequest
        raise BadRequest("知识图谱服务不可用")

    group_id = f"story_{story_id}"
    try:
        result = await graphiti.driver.execute_query(
            """
            MATCH (e:Entity {group_id: $gid})
            WHERE toLower(e.name) = toLower($name)
            DETACH DELETE e
            RETURN count(e) AS deleted
            """,
            params={"gid": group_id, "name": entity_name},
        )
        deleted = 0
        for r in result.records:
            deleted = r.get("deleted") or 0
        return {"deleted": deleted, "ok": deleted > 0}
    except Exception as exc:
        logger.warning("删除实体失败: %s", exc)
        from app.exceptions import UpstreamError
        raise UpstreamError(f"删除实体失败: {exc}") from exc


async def update_entity(
    story_id: int,
    entity_name: str,
    name: str | None = None,
    summary: str | None = None,
) -> dict:
    """更新实体名称和/或摘要（作者纠错）。"""
    graphiti = await get_graphiti()
    if graphiti is None:
        from app.exceptions import BadRequest
        raise BadRequest("知识图谱服务不可用")

    group_id = f"story_{story_id}"
    try:
        set_clauses: list[str] = []
        params: dict = {"gid": group_id, "name": entity_name}
        if name is not None:
            set_clauses.append("e.name = $new_name")
            params["new_name"] = name
        if summary is not None:
            set_clauses.append("e.summary = $new_summary")
            params["new_summary"] = summary
        if not set_clauses:
            return {"updated": 0, "ok": False}

        set_stmt = ", ".join(set_clauses)
        result = await graphiti.driver.execute_query(
            f"""
            MATCH (e:Entity {{group_id: $gid}})
            WHERE toLower(e.name) = toLower($name)
            SET {set_stmt}
            RETURN count(e) AS updated
            """,
            params=params,
        )
        updated = 0
        for r in result.records:
            updated = r.get("updated") or 0
        return {"updated": updated, "ok": updated > 0}
    except Exception as exc:
        logger.warning("更新实体失败: %s", exc)
        from app.exceptions import UpstreamError
        raise UpstreamError(f"更新实体失败: {exc}") from exc


async def get_entity_detail(story_id: int, entity_name: str) -> dict:
    """获取实体的详细信息 + 所有关系 + 相关事件。"""
    graphiti = await get_graphiti()
    entity_node = None
    relationships: list[dict] = []
    events: list[dict] = []
    if graphiti is not None:
        group_id = f"story_{story_id}"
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
                "attributes": _parse_attrs(row.get("attributes")),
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
                attributes = _parse_attrs(row.get("attributes"))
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


async def get_graph_insight(story_id: int) -> dict:
    """图洞察：节点度数（中心性）+ 关键实体。"""
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"degrees": {}, "top": []}

    group_id = f"story_{story_id}"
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


async def get_graph_path(story_id: int, source: str, target: str) -> dict:
    """两人之间的最短关系链（Cypher shortestPath）。"""
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"found": False, "path": [], "edges": []}

    group_id = f"story_{story_id}"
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


async def reset_graph(story_id: int) -> None:
    """重置图谱（删除 group 下所有数据）。"""
    from app.exceptions import UpstreamError

    graphiti = await get_graphiti()
    if graphiti is None:
        raise UpstreamError("知识图谱服务不可用，无法重置")

    group_id = f"story_{story_id}"
    try:
        # Graphiti 0.29 已没有 delete_group()，直接按 group_id 删除
        # Entity / Episodic / Community 等全部节点，DETACH 同时清理边。
        await graphiti.driver.execute_query(
            """
            MATCH (n)
            WHERE n.group_id = $gid
            DETACH DELETE n
            """,
            params={"gid": group_id},
        )
    except Exception as exc:
        logger.exception("图谱清理失败 story_id=%s", story_id)
        raise UpstreamError("图谱清理失败，未重置任何构建状态") from exc

