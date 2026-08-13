"""
角色档案二次丰富服务（借鉴 MiroFish OasisProfileGenerator）。

核心思路：
1. 从图谱中拉取角色实体
2. 用图谱检索获取角色的关系、事件、伏笔等上下文
3. 用 LLM 生成详细人设（性格、动机、行为倾向、MBTI、关系网等）
4. 结果可写入设定面板，也可供角色推演/访谈使用
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.services.novel_graph_service import search_graph, get_character_relationships

logger = get_logger("services.character_profile")


@dataclass
class EnrichedProfile:
    """丰富后的角色档案。"""
    name: str
    role_type: str = ""           # 主角/配角/反派/路人
    personality: str = ""         # 性格特点
    motivation: str = ""          # 核心动机
    behavior_tendency: str = ""   # 行为倾向
    current_state: str = ""       # 当前状态
    mbti: str = ""                # MBTI 类型
    arc: str = ""                 # 角色弧线
    relationships: list[dict] = field(default_factory=list)
    unsolved_foreshadowing: list[str] = field(default_factory=list)
    dialogue_style: str = ""      # 对话风格（给访谈用）
    key_quotes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "role_type": self.role_type,
            "personality": self.personality,
            "motivation": self.motivation,
            "behavior_tendency": self.behavior_tendency,
            "current_state": self.current_state,
            "mbti": self.mbti,
            "arc": self.arc,
            "relationships": self.relationships,
            "unsolved_foreshadowing": self.unsolved_foreshadowing,
            "dialogue_style": self.dialogue_style,
            "key_quotes": self.key_quotes,
        }

    def to_setting_panel(self) -> dict:
        """转为设定面板 CharacterOption 格式。"""
        return {
            "id": f"enriched-{self.name}",
            "name": self.name,
            "roleType": "main" if "主" in self.role_type else "secondary",
            "gender": "未知",
            "tag": self.mbti or self.personality[:8],
            "personality": f"{self.personality}。动机：{self.motivation}",
        }


# ─── Prompt ──────────────────────────────────────────

_ENRICH_PROMPT = """你是一位资深小说编辑，擅长深度剖析角色。

根据以下从小说知识图谱中提取的角色信息，生成一份详细的角色行为档案。

## 角色基本信息
名称：{name}
类型：{role_type}

## 图谱中检索到的上下文
{context}

## 输出要求

输出纯JSON（不要markdown包裹）：
{{
  "role_type": "角色定位（主角/配角/反派/导师/亦敌亦友等）",
  "personality": "性格特点描述（3-5句话，包含核心性格、表层性格、深层矛盾）",
  "motivation": "核心动机（角色最想要什么，为什么）",
  "behavior_tendency": "行为倾向（在压力下会怎么做，在利益面前会怎么做）",
  "current_state": "当前状态（最新章节中角色的处境和情绪）",
  "mbti": "MBTI类型（如INTJ、ENFP等，带简要说明）",
  "arc": "角色弧线（角色从开始到现在的变化轨迹）",
  "dialogue_style": "对话风格（角色说话的语气、常用词汇、口头禅）",
  "key_quotes": ["角色说过的关键台词或体现性格的话（1-3句）"]
}}

注意：
1. 所有分析必须基于图谱中检索到的信息，不要凭空编造
2. 如果信息不足，用"暂无足够信息"标注，不要编造
3. personality 要写出角色的矛盾和深度，不要写成标签堆砌"""


async def enrich_character_profile(
    story_id: int,
    character_name: str,
    character_role_type: str = "",
) -> EnrichedProfile:
    """从图谱检索上下文，用 LLM 生成详细角色档案。

    档案生成后写回 Neo4j 角色节点的 attributes（enriched_* 字段），
    下次直接读缓存，避免每次访谈/推演都调 LLM。
    """
    from app.services.text_model import TextModelConfig, complete_chat
    from app.services import llm_endpoint_service
    from app.core.database import SessionLocal
    from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind

    # ── Step 0: 读缓存（Neo4j 角色节点 attributes.enriched_*） ──
    cached = await _load_cached_profile(story_id, character_name)
    if cached is not None:
        return cached

    # ── Step 1: 从图谱收集上下文 ──
    context_parts: list[str] = []

    # 检索角色相关的所有事实
    char_search = await search_graph(story_id, character_name, num_results=20)
    facts = []
    for edge in char_search.get("edges", []):
        fact = edge.get("fact", "")
        if fact:
            facts.append(fact)
    if facts:
        context_parts.append("### 相关事实\n" + "\n".join(f"- {f}" for f in facts[:20]))

    # 检索角色关系
    rels = await get_character_relationships(story_id, character_name)
    if rels:
        rel_strs = []
        for r in rels:
            target = r.get("target_node_name") or r.get("source_node_name") or "?"
            rel_type = r.get("fact", r.get("name", "?"))
            rel_strs.append(f"- 与 {target}: {rel_type}")
        context_parts.append("### 人物关系\n" + "\n".join(rel_strs))

    # 检索角色相关的伏笔
    fs_search = await search_graph(story_id, f"{character_name} 伏笔 暗示 预言", num_results=10)
    foreshadowing = []
    for edge in fs_search.get("edges", []):
        fact = edge.get("fact", "")
        if fact and any(kw in fact for kw in ["伏笔", "暗示", "预言", "秘密", "谜"]):
            foreshadowing.append(fact)
    if foreshadowing:
        context_parts.append("### 相关伏笔\n" + "\n".join(f"- {f}" for f in foreshadowing))

    context = "\n\n".join(context_parts) or "暂无图谱信息"

    # ── Step 2: LLM 生成档案 ──
    db = SessionLocal()
    try:
        ep = db.query(LLMEndpoint).filter(
            LLMEndpoint.is_active == True,  # noqa: E712
            LLMEndpoint.kind == LLMEndpointKind.text,
        ).first()
        if not ep:
            return EnrichedProfile(name=character_name, role_type=character_role_type)
        api_key = llm_endpoint_service.decode_api_key(ep)
        cfg = TextModelConfig(
            api_key=api_key, base_url=ep.base_url, model=ep.model,
            protocol=getattr(ep, "protocol", "openai"),
        )
    finally:
        db.close()

    prompt = _ENRICH_PROMPT.format(
        name=character_name,
        role_type=character_role_type or "未知",
        context=context[:4000],
    )
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": f"请生成 {character_name} 的详细角色档案。"},
    ]

    try:
        raw = await complete_chat(messages, cfg, timeout=60, max_tokens=2048)
        if not raw:
            return EnrichedProfile(name=character_name, role_type=character_role_type)

        raw = raw.strip()
        if raw.startswith("```"):
            lines = raw.split("\n")
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            raw = "\n".join(lines).strip()

        import re
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            match = re.search(r"\{[\s\S]*\}", raw)
            if not match:
                return EnrichedProfile(name=character_name, role_type=character_role_type)
            data = json.loads(match.group(0))

        profile = EnrichedProfile(
            name=character_name,
            role_type=data.get("role_type", character_role_type),
            personality=data.get("personality", ""),
            motivation=data.get("motivation", ""),
            behavior_tendency=data.get("behavior_tendency", ""),
            current_state=data.get("current_state", ""),
            mbti=data.get("mbti", ""),
            arc=data.get("arc", ""),
            dialogue_style=data.get("dialogue_style", ""),
            key_quotes=data.get("key_quotes", []),
            relationships=rels,
            unsolved_foreshadowing=foreshadowing,
        )
        # 写回图谱缓存（后台，不阻塞）
        import asyncio
        asyncio.create_task(_save_cached_profile(story_id, character_name, profile))
        return profile
    except Exception as e:
        logger.warning("角色档案生成失败 (%s): %s", character_name, e)
        return EnrichedProfile(name=character_name, role_type=character_role_type)


async def _load_cached_profile(story_id: int, character_name: str) -> EnrichedProfile | None:
    """从 Neo4j 角色节点读取缓存的丰富档案。"""
    try:
        from app.services.novel_graph_service import get_graphiti
        graphiti = await get_graphiti()
        if graphiti is None:
            return None
        records = await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid AND 'Character' IN labels(n)
              AND n.name = $name AND n.enriched_profile IS NOT NULL
            RETURN n.enriched_profile AS profile
            """,
            params={"gid": f"story_{story_id}", "name": character_name},
        )
        for r in records.records:
            raw = r.get("profile")
            if not raw:
                continue
            data = json.loads(raw) if isinstance(raw, str) else raw
            return EnrichedProfile(
                name=character_name,
                role_type=data.get("role_type", ""),
                personality=data.get("personality", ""),
                motivation=data.get("motivation", ""),
                behavior_tendency=data.get("behavior_tendency", ""),
                current_state=data.get("current_state", ""),
                mbti=data.get("mbti", ""),
                arc=data.get("arc", ""),
                dialogue_style=data.get("dialogue_style", ""),
                key_quotes=data.get("key_quotes", []),
            )
    except Exception as e:
        logger.debug("角色档案缓存读取失败 (%s): %s", character_name, e)
    return None


async def _save_cached_profile(story_id: int, character_name: str, profile: EnrichedProfile) -> None:
    """把丰富档案写回 Neo4j 角色节点（enriched_profile JSON 属性）。"""
    try:
        from app.services.novel_graph_service import get_graphiti
        graphiti = await get_graphiti()
        if graphiti is None:
            return
        payload = json.dumps(profile.to_dict(), ensure_ascii=False)
        await graphiti.driver.execute_query(
            """
            MATCH (n:Entity)
            WHERE n.group_id = $gid AND 'Character' IN labels(n)
              AND n.name = $name
            SET n.enriched_profile = $payload
            """,
            params={"gid": f"story_{story_id}", "name": character_name, "payload": payload},
        )
        logger.info("角色档案已写回图谱: %s", character_name)
    except Exception as e:
        logger.debug("角色档案写回失败 (%s): %s", character_name, e)


async def batch_enrich_character_profiles(
    story_id: int,
    characters: list[dict],
    max_parallel: int = 5,
) -> list[EnrichedProfile]:
    """并行生成多个角色的详细档案。

    characters: [{"name": "张三", "role_type": "主角"}, ...]
    max_parallel: 最大并行数，避免 LLM 限流
    """
    import asyncio

    semaphore = asyncio.Semaphore(max_parallel)
    results: list[EnrichedProfile] = []

    async def _enrich_with_limit(char: dict) -> EnrichedProfile:
        async with semaphore:
            return await enrich_character_profile(
                story_id=story_id,
                character_name=char.get("name", ""),
                character_role_type=char.get("role_type", ""),
            )

    tasks = [_enrich_with_limit(c) for c in characters]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    # 处理异常
    final: list[EnrichedProfile] = []
    for i, r in enumerate(results):
        if isinstance(r, Exception):
            logger.warning("批量角色档案生成失败 (%s): %s", characters[i].get("name", "?"), r)
            final.append(EnrichedProfile(name=characters[i].get("name", "?")))
        else:
            final.append(r)
    return final
