"""图谱实体合并去重：同名合并 + LLM 别名归并。

从 novel_graph_service.py 拆出。Graphiti 增量灌入时跨章同名/别名实体
可能未被合并，这里提供两阶段去重：
1. merge_duplicate_entities：精确同名合并
2. merge_alias_entities：LLM 识别别名分组（真名 vs 称谓/视角词）
"""
from __future__ import annotations

import json
import math
import re

from app.core.logging import get_logger
from app.services.graphiti_client import get_graphiti

logger = get_logger("services.novel_graph")


def _merge_attr_values(keep_attr: object, dup_attr: object) -> str | None:
    """合并两个 attributes 值（可能是 JSON 字符串、Map 或 None），keep 优先补缺。

    Graphiti 存的 attributes 有时是 JSON 字符串、有时是 None，不能假设是 Map。
    """
    if keep_attr is None:
        return dup_attr if dup_attr is not None else None
    if dup_attr is None:
        return keep_attr
    # 都非 None：尝试解析为 dict 合并（keep 覆盖 dup，dup 补缺）
    try:
        kd = json.loads(keep_attr) if isinstance(keep_attr, str) else keep_attr
        dd = json.loads(dup_attr) if isinstance(dup_attr, str) else dup_attr
        if isinstance(kd, dict) and isinstance(dd, dict):
            return json.dumps({**dd, **kd}, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        pass
    # 解析失败或非 dict：保留 keep 的
    return keep_attr if isinstance(keep_attr, str) else json.dumps(keep_attr, ensure_ascii=False)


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
        # 按 name 分组（不再按 name+type_labels 分组）：同名实体即使标签不一致
        # （如一个带 Character、一个仅 Entity）也应合并--这是抽取时标签缺失导致的重复，
        # 不合并会留下同名重复节点。仅在标签明确冲突（如 Character vs Location）时跳过。
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid
            WITH n.name AS name, collect(n) AS nodes
            WHERE size(nodes) > 1
            RETURN name,
                   [x IN nodes | x.uuid] AS uuids,
                   [x IN nodes | [l IN labels(x) WHERE l <> 'Entity']] AS label_sets
            """,
            params={"gid": group_id},
        )
        for r in records.records:
            uuids = r.get("uuids") or []
            label_sets = r.get("label_sets") or []
            if len(uuids) < 2:
                continue
            # 标签明确冲突（两个不同的非空类型，如 Character vs Location）-> 可能同名不同实体，跳过
            non_empty_types = [ls[0] for ls in label_sets if ls]
            if len(set(non_empty_types)) > 1:
                continue
            # 保留有类型标签的节点（更完整），其余合并进来
            keep_idx = next((i for i, ls in enumerate(label_sets) if ls), 0)
            keep_uuid = uuids[keep_idx]
            for i, dup_uuid in enumerate(uuids):
                if i == keep_idx:
                    continue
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
（注意：相似可能是同一人，也可能是关系密切的不同人，如父女/夫妻--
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

_SAFE_NAME_PREFIXES = (
    "著名的",
    "著名",
    "富有的",
    "富裕",
    "小提琴家",
    "法国小提琴家",
)

_SAFE_ROLE_ALIASES = {
    frozenset({"妈妈", "母亲", "主角的母亲", "涅朵奇卡的母亲", "涅朵奇卡的亲生母亲"}),
    frozenset({"父亲", "爸爸", "主角的生父", "主角的父亲", "涅朵奇卡的父亲"}),
}
_SAFE_ROLE_CANONICAL = {
    "妈妈": frozenset({"妈妈", "母亲", "主角的母亲", "涅朵奇卡的母亲", "涅朵奇卡的亲生母亲"}),
    "父亲": frozenset({"父亲", "爸爸", "主角的生父", "主角的父亲", "涅朵奇卡的父亲"}),
}

# 人工校对过的作品级别别名。只对指定作品启用，避免把另一部小说中
# 同名的公爵、萨沙或歌唱老师误合并。
_MANUAL_STORY_ALIAS_GROUPS: dict[int, tuple[tuple[str, tuple[str, ...]], ...]] = {
    19: (
        ("涅朵奇卡", ("安娜", "安涅塔", "主角")),
        ("叶菲莫夫", ("叶戈尔·彼得罗维奇", "叶戈尔·彼得罗维奇·叶菲莫夫")),
        ("Х公爵", ("公爵",)),
        ("萨沙", ("小萨沙",)),
        ("Б.", ("音乐家Б.",)),
        ("阿列克桑德拉·米哈伊洛夫娜", ("阿列克桑德拉",)),
        ("莱奥塔尔夫人", ("歌唱老师",)),
    ),
}


def _alias_name_priority(name: str) -> int:
    """别名归并的名字保留优先级：真名/全名 > 称谓/视角词。"""
    if name in _ALIAS_WEAK_NAMES:
        return 0
    # 全名（含·）或较长名优先；同等条件下更长的名字更可能是完整称呼
    if "·" in name or len(name) >= 4:
        return 2 + (1 if len(name) >= 6 else 0)
    return 1


def _safe_alias_pairs(names: list[str]) -> list[tuple[str, str]]:
    """Return only high-confidence alias pairs; never use semantic similarity here."""
    pairs: list[tuple[str, str]] = []
    name_set = set(names)
    for alias_group in _SAFE_ROLE_ALIASES:
        present = sorted(alias_group & name_set)
        if len(present) > 1:
            keep = next(
                (canonical for canonical, group in _SAFE_ROLE_CANONICAL.items()
                 if group == alias_group and canonical in name_set),
                max(present, key=_alias_name_priority),
            )
            pairs.extend((keep, name) for name in present if name != keep)

    for name in names:
        for prefix in _SAFE_NAME_PREFIXES:
            if not name.startswith(prefix):
                continue
            candidate = name[len(prefix):].strip()
            if candidate in name_set and candidate != name:
                pairs.append((candidate, name))
        # Full names such as "叶戈尔·叶菲莫夫" can safely collapse to an
        # exact surname already present. Require the separator and an exact
        # existing suffix to avoid merging ordinary related names.
        if "·" in name:
            for candidate in names:
                if candidate != name and name.endswith(f"·{candidate}"):
                    pairs.append((candidate, name))
    return pairs


def _manual_alias_pairs(story_id: int, names: list[str]) -> list[tuple[str, str]]:
    """Return only user-confirmed aliases for a specific story."""
    name_set = set(names)
    pairs: list[tuple[str, str]] = []
    for canonical, aliases in _MANUAL_STORY_ALIAS_GROUPS.get(story_id, ()):
        if canonical not in name_set:
            continue
        pairs.extend((canonical, alias) for alias in aliases if alias in name_set)
    return pairs


def _evidence_alias_pairs(names: list[str], facts: list[str]) -> list[tuple[str, str]]:
    """Find weak role names whose referent is explicitly stated in a fact."""
    name_set = set(names)
    pairs: set[tuple[str, str]] = set()
    role_needles = {
        "继父": ("的继父", "继父"),
        "父亲": ("的亲生父亲", "的父亲"),
    }
    for fact in facts:
        text = str(fact or "").strip()
        if "是" not in text:
            continue
        subject = text.split("是", 1)[0].strip("「」\"' ")
        if subject not in name_set:
            continue
        for weak, needles in role_needles.items():
            if weak in name_set and any(needle in text for needle in needles):
                pairs.add((subject, weak))

        direct_name = re.match(
            r"^(.+?)是(.+?)的(?:本名|名字)(?:[，。；]|$)", text
        )
        if direct_name:
            alias, canonical = (part.strip() for part in direct_name.groups())
            if alias in name_set and canonical in name_set and alias != canonical:
                pairs.add((canonical, alias))

        pet_name = re.match(
            r"^(.+?)是.+?对(.+?)的(?:爱称|小名)", text
        )
        if pet_name:
            alias, canonical = (part.strip() for part in pet_name.groups())
            if alias in name_set and canonical in name_set and alias != canonical:
                pairs.add((canonical, alias))
    return sorted(pairs)


def _title_protagonist_name(title: str, names: list[str]) -> str | None:
    """Use an exact eponymous title prefix as protagonist evidence."""
    prefix = re.split(r"[：:（(]", title or "", maxsplit=1)[0].strip()
    if len(prefix) >= 2 and prefix in set(names):
        return prefix
    return None


async def merge_deterministic_alias_entities(story_id: int) -> dict:
    """Merge high-confidence aliases without an additional model request."""
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"groups": 0, "removed": 0}

    group_id = f"story_{story_id}"
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid AND 'Character' IN labels(n)
            OPTIONAL MATCH (n)-[rel]-(other:Entity)
            WHERE type(rel) <> 'MENTIONS'
            RETURN n.name AS name, n.uuid AS uuid, count(rel) AS degree
            ORDER BY n.name
            """,
            params={"gid": group_id},
        )
        by_name: dict[str, list[str]] = {}
        degree_by_name: dict[str, int] = {}
        for record in records.records:
            name = str(record.get("name") or "").strip()
            uuid = record.get("uuid")
            if name and uuid:
                by_name.setdefault(name, []).append(uuid)
                degree_by_name[name] = max(
                    degree_by_name.get(name, 0), int(record.get("degree") or 0)
                )

        fact_records = await graphiti.driver.execute_query(
            """
            MATCH (s:Entity {group_id: $gid})-[r]->(t:Entity {group_id: $gid})
            WHERE r.fact IS NOT NULL
            RETURN r.fact AS fact
            """,
            params={"gid": group_id},
        )
        evidence_pairs = _evidence_alias_pairs(
            list(by_name), [r.get("fact") for r in fact_records.records]
        )
        if "主角" in by_name:
            from app.core.database import SessionLocal
            from app.models.story import Story

            db = SessionLocal()
            try:
                story_title = db.query(Story.title).filter(Story.id == story_id).scalar() or ""
            finally:
                db.close()
            protagonist = _title_protagonist_name(story_title, list(by_name))
            if protagonist:
                evidence_pairs.append((protagonist, "主角"))

        removed = 0
        groups = 0
        candidates_by_alias: dict[str, set[str]] = {}
        for keep_name, alias_name in (
            _manual_alias_pairs(story_id, list(by_name))
            + _safe_alias_pairs(list(by_name))
            + evidence_pairs
        ):
            if keep_name != alias_name:
                candidates_by_alias.setdefault(alias_name, set()).add(keep_name)

        for alias_name, candidates in candidates_by_alias.items():
            keep_name = max(
                candidates,
                key=lambda name: (degree_by_name.get(name, 0), _alias_name_priority(name)),
            )
            keep_uuids = by_name.get(keep_name, [])
            alias_uuids = by_name.get(alias_name, [])
            if not keep_uuids or not alias_uuids:
                continue
            keep_uuid = keep_uuids[0]
            group_removed = 0
            for dup_uuid in alias_uuids:
                if dup_uuid == keep_uuid:
                    continue
                await _merge_one_duplicate(graphiti, keep_uuid, dup_uuid, group_id)
                group_removed += 1
            if group_removed:
                groups += 1
                removed += group_removed

        # 即使副档案此前已经删除，也把人工确认的称呼保存在主档案，
        # 供界面展示和后续按别名检索。
        for canonical, aliases in _MANUAL_STORY_ALIAS_GROUPS.get(story_id, ()):
            alias_record = await graphiti.driver.execute_query(
                """
                MATCH (n:Entity {group_id: $gid, name: $name})
                RETURN n.aliases AS aliases
                """,
                params={"gid": group_id, "name": canonical},
            )
            if not alias_record.records:
                continue
            existing = alias_record.records[0].get("aliases") or []
            if isinstance(existing, str):
                existing = [existing]
            merged_aliases = sorted({str(a) for a in [*existing, *aliases] if a and a != canonical})
            await graphiti.driver.execute_query(
                """
                MATCH (n:Entity {group_id: $gid, name: $name})
                SET n.aliases = $aliases
                """,
                params={"gid": group_id, "name": canonical, "aliases": merged_aliases},
            )
        if removed:
            logger.info(
                "确定性角色别名归并 story=%s: %d 组, 删除 %d 个节点",
                story_id, groups, removed,
            )
        return {"groups": groups, "removed": removed}
    except Exception as e:
        logger.warning("确定性角色别名归并失败 story=%s: %s", story_id, e)
        return {"groups": 0, "removed": 0}


_NON_CHARACTER_MARKERS = (
    "斗牛犬", "狗", "猫", "马", "动物", "宠物", "玩偶", "木偶", "玩具",
    "核桃小人", "雕像", "画像", "肖像",
)
_BACKGROUND_CHARACTER_MARKERS = (
    "穿", "漂亮的", "高大的", "头发", "鼻子上", "老人", "女士", "绅士",
    "女人", "制服", "路人", "保姆", "男仆", "委托人", "事务助理",
)


def _is_non_character_entity(name: str, facts: str) -> bool:
    """Return true only when evidence identifies this entity as an animal/object.

    A marker appearing anywhere in a relationship fact is not enough: a valid
    person may merely own, rescue, or discuss a dog. Require either a marker in
    the entity name itself or an explicit subject-predicate statement such as
    ``法斯塔夫是公爵家的斗牛犬``.
    """
    if any(marker in name for marker in _NON_CHARACTER_MARKERS):
        return True
    if not name or not facts:
        return False
    escaped_name = re.escape(name)
    markers = "|".join(re.escape(marker) for marker in _NON_CHARACTER_MARKERS)
    explicit_patterns = (
        rf"{escaped_name}(?:实际)?是[^。；，]{{0,24}}(?:{markers})",
        rf"{escaped_name}(?:原名|本名)[^。；，]{{0,12}}(?:{markers})",
        rf"称{escaped_name}为[^。；，]{{0,16}}(?:{markers})",
    )
    return any(re.search(pattern, facts) for pattern in explicit_patterns)


async def prune_low_signal_characters(story_id: int) -> dict:
    """Remove character labels that have no usable story evidence.

    This is deliberately conservative: a named or well-connected secondary
    character is retained. Only isolated nodes, clear animal/object mentions,
    and one-off descriptive background figures are removed.
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"removed": 0}
    try:
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid AND 'Character' IN labels(n)
            OPTIONAL MATCH (n)-[r]-(other:Entity)
            WHERE type(r) <> 'MENTIONS'
            RETURN n.uuid AS uuid, n.name AS name, count(r) AS degree,
                   collect(coalesce(r.fact, ''))[0..12] AS facts
            """,
            params={"gid": f"story_{story_id}"},
        )
        removed = 0
        for record in records.records:
            uuid = record.get("uuid")
            name = str(record.get("name") or "").strip()
            degree = int(record.get("degree") or 0)
            facts = " ".join(str(f) for f in (record.get("facts") or []))
            animal_or_object = _is_non_character_entity(name, facts)
            descriptive_one_off = (
                degree == 0
                and any(marker in name for marker in _BACKGROUND_CHARACTER_MARKERS)
                and "·" not in name
            )
            if not uuid or (degree == 0) or animal_or_object or descriptive_one_off:
                await graphiti.driver.execute_query(
                    "MATCH (n:Entity {uuid: $uuid}) DETACH DELETE n",
                    params={"uuid": uuid},
                )
                removed += 1
        if removed:
            logger.info("低信号角色清洗 story=%s: 删除 %d 个节点", story_id, removed)
        return {"removed": removed}
    except Exception as e:
        logger.warning("低信号角色清洗失败 story=%s: %s", story_id, e)
        return {"removed": 0}

async def merge_alias_entities(story_id: int) -> dict:
    """LLM 别名归并：把「指代同一人」的实体合并（真名 vs 称谓/视角词）。

    背景：第一人称小说中「主角/继父/妈妈」与「涅朵奇卡/叶菲莫夫/母亲」
    是同一人，但跨章提取时上下文窗口看不到真名，被建成独立实体。
    精确同名合并（merge_duplicate_entities）救不了--名字不同。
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
        #    关系密切的不同人--交给 LLM 语义判断） ──
        clues = []
        try:
            from app.services.embedding_service import build_embedder_auto
            embedder = build_embedder_auto()
            texts = [
                f"{e['name']}：{e['summary'][:400]}" if e["summary"] else e["name"]
                for e in entity_list
            ]
            vectors = await embedder.create_batch(texts)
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
                LLMEndpoint.is_active == True,  # noqa: E712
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

        text = raw.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{[\s\S]*\}", text)
            if not match:
                return {"groups": 0, "removed": 0}
            data = json.loads(match.group(0))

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

    # 3. 合并 summary/attributes（保留节点缺什么补什么，keep 优先）
    # attributes 实际存的是 JSON 字符串（或 None），不是 Neo4j Map，
    # 不能用 Cypher `+` 合并（会报 Cannot add Map and String）。读出后 Python 合并再写回。
    rec = await graphiti.driver.execute_query(
        """
        MATCH (keep:Entity {uuid: $keep}), (dup:Entity {uuid: $dup})
        RETURN keep.name AS keep_name, dup.name AS dup_name,
               keep.summary AS ksum, dup.summary AS dsum,
               keep.attributes AS kattr, dup.attributes AS dattr,
               keep.aliases AS keep_aliases, dup.aliases AS dup_aliases
        """,
        params={"keep": keep_uuid, "dup": dup_uuid},
    )
    if rec.records:
        row = rec.records[0]
        ksum = row.get("ksum") or ""
        dsum = row.get("dsum") or ""
        merged_summary = ksum if ksum.strip() else dsum
        merged_attrs = _merge_attr_values(row.get("kattr"), row.get("dattr"))
        keep_aliases = row.get("keep_aliases") or []
        dup_aliases = row.get("dup_aliases") or []
        if isinstance(keep_aliases, str):
            keep_aliases = [keep_aliases]
        if isinstance(dup_aliases, str):
            dup_aliases = [dup_aliases]
        merged_aliases = sorted({
            str(alias)
            for alias in [*keep_aliases, *dup_aliases, row.get("dup_name")]
            if alias and alias != row.get("keep_name")
        })
        await graphiti.driver.execute_query(
            """
            MATCH (keep:Entity {uuid: $keep})
            SET keep.summary = $summary,
                keep.attributes = $attrs,
                keep.aliases = $aliases
            """,
            params={
                "keep": keep_uuid,
                "summary": merged_summary,
                "attrs": merged_attrs,
                "aliases": merged_aliases,
            },
        )

    # 4. 删除重复节点
    await graphiti.driver.execute_query(
        "MATCH (n:Entity {uuid: $dup}) DETACH DELETE n",
        params={"dup": dup_uuid},
    )


# ─── 摘要合并概括 ────────────────────────────────────

_CONSOLIDATE_PROMPT = """你是小说编辑。下面是知识图谱中关于角色「{name}」的多段碎片信息（来自不同章节的提取，有大量重复和流水账）。

请合成一份简洁的角色简介，要求：
1. 1-3 句话，不超过 120 字
2. 只概括稳定设定：身份/职业、核心性格、核心动机、重要关系和当前处境
3. 去重：相同信息只说一次
4. 不要罗列每章的细节，不要复述战斗过程、对话或连续事件，不要把多个事件拼成一条“经历流水账”
5. 只基于提供的信息；如果信息不足就省略，不要臆造
6. 忽略作者自序/前言中的文学评论，只保留故事正文中的角色信息

碎片信息：
{fragments}

请输出 JSON：{{"summary": "角色简介", "role_type": "主角/配角/反派/路人", "personality": "性格核心词2-3个", "motivation": "核心动机", "current_state": "当前处境"}}"""


def _parse_entity_attributes(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _summary_from_attributes(name: str, attributes: object, max_chars: int = 180) -> str:
    """直接用抽取出的稳定字段生成角色简介，避免二次 LLM 超时后退化成流水账。"""
    attrs = _parse_entity_attributes(attributes)
    role_type = str(attrs.get("role_type") or "").strip()
    personality = re.sub(r"\s*[,，]\s*", "、", str(attrs.get("personality") or "").strip())
    motivation = str(attrs.get("motivation") or "").strip()
    current_state = str(attrs.get("current_state") or "").strip()
    if sum(bool(x) for x in (role_type, personality, motivation, current_state)) < 2:
        return ""

    parts = []
    identity = name
    if role_type:
        identity += f"是{role_type}"
    if personality:
        identity += f"，性格{personality}"
    parts.append(identity + "。")
    if motivation:
        parts.append(f"核心目标是{motivation.rstrip('。')}。")
    if current_state:
        parts.append(f"当前{current_state.rstrip('。')}。")
    summary = "".join(parts)
    if len(summary) <= max_chars:
        return summary
    return summary[: max_chars - 1].rstrip("，；。") + "。"


async def consolidate_entity_summaries(story_id: int) -> dict:
    """灌入完成后，用已抽取属性生成角色简介。

    Graphiti 开源版默认拼接 edge facts（不调 LLM），导致 summary 变成事实流水账
    堆叠（同一信息重复多遍、夹杂自序评论）。此函数只使用抽取阶段已经得到的
    稳定属性生成简介，不在灌入完成后串行追加 LLM 请求。

    后处理不应让图谱任务为每个角色再等待一次模型请求；没有足够属性时保留
    Graphiti 原摘要，避免长篇作品在 95% 阶段连续超时。
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"consolidated": 0, "skipped": 0}

    group_id = f"story_{story_id}"

    # 取所有需要合并的角色（summary > 150 字符）
    records = await graphiti.driver.execute_query(
        """
        MATCH (e:Entity) WHERE e.group_id = $gid AND 'Character' IN labels(e)
        RETURN e.uuid AS uuid, e.name AS name, e.summary AS summary,
               e.attributes AS attributes
        ORDER BY e.name
        """,
        params={"gid": group_id},
    )

    to_consolidate = []
    for rec in records.records:
        s = rec.get("summary") or ""
        if len(s) > 150:
            to_consolidate.append(rec)

    if not to_consolidate:
        return {"consolidated": 0, "skipped": 0}

    logger.info("摘要合并开始 story=%s: %d 个角色需要合并", story_id, len(to_consolidate))

    consolidated = 0
    for rec in to_consolidate:
        name = rec.get("name", "")
        old_summary = rec.get("summary") or ""
        uuid = rec.get("uuid", "")
        try:
            stable_summary = _summary_from_attributes(name, rec.get("attributes"))
            if stable_summary:
                await graphiti.driver.execute_query(
                    "MATCH (e:Entity {uuid: $uuid}) SET e.summary = $summary",
                    params={"uuid": uuid, "summary": stable_summary},
                )
                consolidated += 1
                continue

            # 没有足够稳定属性时保留 Graphiti 原摘要，不再为每个角色调用一次
            # LLM。这样后处理耗时与角色数量无关，长篇作品不会卡在 95%。
            continue
        except Exception as e:
            logger.warning("摘要合并失败 %s: %r", name, e)

    logger.info("摘要合并完成 story=%s: %d/%d 个角色已合并", story_id, consolidated, len(to_consolidate))
    return {"consolidated": consolidated, "skipped": len(to_consolidate) - consolidated}


# ─── 边合并 + 类型修正 ──────────────────────────────────

def _pick_edge_fact(facts: list[str], max_chars: int = 140) -> str:
    """从重复关系中保留信息量最大的事实，避免二次 LLM 调用拖慢收尾。"""
    unique = list(dict.fromkeys(f.strip() for f in facts if f and f.strip()))
    if not unique:
        return ""
    fact = max(unique, key=lambda item: (len(item), item))
    if len(fact) <= max_chars:
        return fact
    return fact[: max_chars - 1].rstrip("，；。") + "。"

# target 实体类型 -> 应有的关系类型
def _edge_type_for_labels(source_labels: list[str], target_labels: list[str]) -> str:
    """根据边两端实体类型选择业务关系，避免仅看 target 导致地点误标。

    Graphiti 可能给节点附带 Entity 及一个业务 label；未知组合保留
    RELATES_TO，便于作者后续人工校对。
    """
    source = set(source_labels) - {"Entity"}
    target = set(target_labels) - {"Entity"}
    if "Event" in source and "Location" in target:
        return "OCCURS_AT"
    if "Character" in source and "Event" in target:
        return "PARTICIPATES"
    if "Character" in source and "Location" in target:
        return "LIVES_IN"
    if "Location" in source and "Character" in target:
        return "LIVES_IN"
    if "Character" in source and ("Faction" in target or "Organization" in target):
        return "BELONGS_TO"
    if "Character" in source and "Foreshadowing" in target:
        return "FORESHADOWED_BY"
    if "Event" in source and "Foreshadowing" in target:
        return "FORESHADOWED_BY"
    return "RELATES_TO"


async def consolidate_edges(story_id: int) -> dict:
    """灌入完成后，合并重复边 + 修正关系类型。

    Graphiti 每章增量建边不查重（许三观->许玉兰 有 24 条边），
    LLM 还无视 prompt 的类型规则全用 RELATES_TO。此函数：
    1. 对同一对 source->target 的多条 RELATES_TO 边，用 LLM 合成一条 fact
    2. 按 target 实体类型修正关系类型（Event->PARTICIPATES, Location->LIVES_IN...）
    """
    graphiti = await get_graphiti()
    if graphiti is None:
        return {"merged": 0, "retyped": 0}

    group_id = f"story_{story_id}"

    # ── 1. 合并重复边 ──
    dup_pairs = await graphiti.driver.execute_query(
        """
        MATCH (s:Entity {group_id: $gid})-[rel:RELATES_TO]->(t:Entity {group_id: $gid})
        WITH s, t, collect(rel) AS edges, count(*) AS cnt
        WHERE cnt > 1
        RETURN s.name AS source, t.name AS target, cnt,
               [e IN edges | e.fact] AS facts,
               s.uuid AS s_uuid, t.uuid AS t_uuid,
               labels(s) AS s_labels, labels(t) AS t_labels
        ORDER BY cnt DESC
        """,
        params={"gid": group_id},
    )

    merged = 0
    for rec in dup_pairs.records:
        source = rec.get("source", "")
        target = rec.get("target", "")
        facts = [f for f in (rec.get("facts") or []) if f][:15]
        s_uuid = rec.get("s_uuid", "")
        t_uuid = rec.get("t_uuid", "")
        s_labels = rec.get("s_labels") or []
        t_labels = rec.get("t_labels") or []
        if not facts:
            continue
        try:
            new_fact = _pick_edge_fact(facts)
            if not new_fact:
                continue

            # 决定正确的关系类型
            rel_type = _edge_type_for_labels(s_labels, t_labels)

            # 删旧边，建新边
            await graphiti.driver.execute_query(
                "MATCH (s:Entity {uuid: $s})-[rel:RELATES_TO]->(t:Entity {uuid: $t}) DELETE rel",
                params={"s": s_uuid, "t": t_uuid},
            )
            await graphiti.driver.execute_query(
                f"MATCH (s:Entity {{uuid: $s}}) "
                f"MATCH (t:Entity {{uuid: $t}}) "
                f"MERGE (s)-[r:{rel_type}]->(t) SET r.fact = $f",
                params={"s": s_uuid, "t": t_uuid, "f": new_fact},
            )
            merged += 1
        except Exception as e:
            logger.warning("边合并失败 %s->%s: %s", source, target, e)

    logger.info("边合并完成 story=%s: %d/%d 组", story_id, merged, len(dup_pairs.records))

    # ── 2. 修正剩余 RELATES_TO 的类型（非重复边）──
    retyped = 0
    records = await graphiti.driver.execute_query(
        """
        MATCH (s:Entity {group_id: $gid})-[rel:RELATES_TO]->(t:Entity {group_id: $gid})
        RETURN s.uuid AS s, t.uuid AS t, rel.fact AS fact,
               labels(s) AS s_labels, labels(t) AS t_labels
        """,
        params={"gid": group_id},
    )
    for rec in records.records:
        s = rec.get("s", "")
        t = rec.get("t", "")
        fact = rec.get("fact") or ""
        new_type = _edge_type_for_labels(rec.get("s_labels") or [], rec.get("t_labels") or [])
        if new_type == "RELATES_TO":
            continue
        try:
            await graphiti.driver.execute_query(
                "MATCH (s:Entity {uuid: $s})-[rel:RELATES_TO]->(t:Entity {uuid: $t}) DELETE rel",
                params={"s": s, "t": t},
            )
            await graphiti.driver.execute_query(
                f"MATCH (s:Entity {{uuid: $s}}) "
                f"MATCH (t:Entity {{uuid: $t}}) "
                f"MERGE (s)-[r:{new_type}]->(t) SET r.fact = $f",
                params={"s": s, "t": t, "f": fact},
            )
            retyped += 1
        except Exception as e:
            logger.warning("边类型修正失败 %s->%s: %s", s, t, e)

    logger.info("边类型修正完成 story=%s: %d 条边已重标", story_id, retyped)
    return {"merged": merged, "retyped": retyped}
