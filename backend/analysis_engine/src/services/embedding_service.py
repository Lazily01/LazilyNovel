"""Embedding service: pgvector (Postgres) + semantic search.

向量存储统一到主应用 Postgres（pgvector 扩展，表由 Alembic 迁移
a7f3e9d2c1b5 创建），ChromaDB 已退役。

Embedding 来源优先级：
1. 主应用「AI 模型设置」里激活的 embedding 端点（Ollama / OpenAI 兼容）
2. 本地 Ollama bge-m3
两者都没有时调用方自行降级（抛 RuntimeError，pipeline 会 warning 跳过）。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import asyncio
import hashlib
import json
import logging
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import and_, delete as sa_delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerChapter, AnalyzerChapterFact, AnalyzerChapterEmbedding, AnalyzerEntityEmbedding
from src.db.database import async_session
from src.infra.config import OLLAMA_BASE_URL

logger = logging.getLogger(__name__)

# pgvector 列固定维度（迁移 a7f3e9d2c1b5：analyzer_chapter_embeddings /
# analyzer_entity_embeddings 均为 1024 维）。写入前必须与当前 embedding
# 端点产出维度一致，否则 Postgres 直接报 vector 维度不匹配错误。
EMBEDDING_DIM = 1024


class EmbeddingDimensionError(RuntimeError):
    """embedding 端点产出维度与 pgvector 列（1024）不一致。"""


# Module-level singleton：embedding 函数（主应用端点变化后 invalidate）
_embed_fn: Any = None


def invalidate_embedding_fn() -> None:
    """主应用 embedding 端点变化后调用，下次取嵌入函数时重建。

    注意：已入库的向量绑定旧向量空间（维度/语义），
    切换 embedding 模型后需重新分析章节以重建向量索引。
    """
    global _embed_fn
    _embed_fn = None


class _ApiEmbeddingFunction:
    """Embedding 调用封装，兼容两种端点形态：

    - Ollama 原生（base_url 含 11434 且非 /v1）→ POST /api/embed
    - OpenAI 兼容 → POST /embeddings
    """

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self._is_ollama = "11434" in base_url and "/v1" not in base_url

    def __call__(self, input: list[str]) -> list[list[float]]:
        if self._is_ollama:
            results: list[list[float]] = []
            with httpx.Client(timeout=60) as client:
                for i in range(0, len(input), 32):
                    batch = input[i:i + 32]
                    resp = client.post(
                        f"{self.base_url}/api/embed",
                        json={"model": self.model, "input": batch},
                    )
                    resp.raise_for_status()
                    results.extend(resp.json()["embeddings"])
            return results

        headers = {"Authorization": f"Bearer {self.api_key}"}
        results: list[list[float]] = []
        with httpx.Client(timeout=60) as client:
            for i in range(0, len(input), 32):
                batch = input[i:i + 32]
                resp = client.post(
                    f"{self.base_url}/embeddings",
                    json={"model": self.model, "input": batch},
                    headers=headers,
                )
                resp.raise_for_status()
                results.extend(d["embedding"] for d in resp.json()["data"])
        return results

    def name(self) -> str:
        return f"api-{self.model}"


class _OllamaEmbeddingFunction:
    """本地 Ollama bge-m3（1024 维多语言）。"""

    def __init__(self, model: str = "bge-m3", base_url: str = OLLAMA_BASE_URL):
        self.model = model
        self.base_url = base_url.rstrip("/")

    def __call__(self, input: list[str]) -> list[list[float]]:
        results: list[list[float]] = []
        with httpx.Client(timeout=60) as client:
            for i in range(0, len(input), 32):
                batch = input[i:i + 32]
                resp = client.post(
                    f"{self.base_url}/api/embed",
                    json={"model": self.model, "input": batch},
                )
                resp.raise_for_status()
                results.extend(resp.json()["embeddings"])
        return results

    def name(self) -> str:
        return f"ollama-{self.model}"


def _get_embed_fn() -> Any | None:
    global _embed_fn
    if _embed_fn is not None:
        return _embed_fn

    # 最高优先：主应用「AI 模型设置」里激活的 embedding 端点。
    try:
        from src.db import main_app_bridge

        ep = main_app_bridge.fetch_active_embedding_endpoint_sync()
        if ep:
            _embed_fn = _ApiEmbeddingFunction(
                base_url=ep["base_url"], api_key=ep["api_key"], model=ep["model"],
            )
            logger.info("Embedding: 主应用激活端点 (%s)", ep["model"])
            return _embed_fn
    except Exception as e:
        logger.warning("主应用 embedding 端点不可用 (%s)，降级本地", e)

    # 降级：本地 Ollama bge-m3。
    try:
        with httpx.Client(timeout=5) as client:
            tags = client.get(f"{OLLAMA_BASE_URL}/api/tags")
            tags.raise_for_status()
            models = {m.get("name", "") for m in tags.json().get("models", [])}
        if any("bge-m3" in m for m in models):
            _embed_fn = _OllamaEmbeddingFunction(model="bge-m3")
            logger.info("Embedding: local Ollama bge-m3")
            return _embed_fn
    except Exception as e:
        logger.warning("Ollama embed unavailable (%s)", e)

    logger.warning("Embedding: 无可用的 embedding 端点，语义检索停用")
    return None


def _embed_texts(texts: list[str], *, embed_fn: Any = None) -> list[list[float]]:
    fn = embed_fn if embed_fn is not None else _get_embed_fn()
    if fn is None:
        raise RuntimeError("no embedding endpoint configured")
    vectors = fn(texts)
    if len(vectors) != len(texts):
        raise RuntimeError(f"embedding 返回 {len(vectors)} 条，输入为 {len(texts)} 条，未写入部分索引")
    return vectors


def _embedding_space_id(fn: Any, dimensions: int) -> str:
    """Coordinate-space identity excludes credentials and normalizes endpoint URL."""
    url = urlsplit(getattr(fn, "base_url", ""))
    host = (url.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = url.port
    if port is not None and (url.scheme.lower(), port) not in (("https", 443), ("http", 80)):
        host += f":{port}"
    base_url = urlunsplit((url.scheme.lower(), host, url.path.rstrip("/"), "", ""))
    protocol = "ollama" if isinstance(fn, _OllamaEmbeddingFunction) or getattr(fn, "_is_ollama", False) else "openai"
    spec = {"protocol": protocol, "base_url": base_url,
            "model": getattr(fn, "model", ""), "dimensions": dimensions}
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode("utf-8")).hexdigest()


def _embed_with_space(texts: list[str]) -> tuple[list[list[float]], str]:
    # 绑定实际发出该次请求的函数对象，激活模型期间也不把旧向量标成新空间。
    fn = _get_embed_fn()
    if fn is None:
        raise RuntimeError("no embedding endpoint configured")
    vectors = _embed_texts(texts, embed_fn=fn)
    _guard_embedding_dims(vectors)
    return vectors, _embedding_space_id(fn, len(vectors[0]))


def _guard_embedding_dims(vecs: list[list[float]]) -> None:
    """写入 pgvector 前校验维度：不一致即业务错误，要求重建索引。

    切换 embedding 模型（如 1024 维 bge-m3 → 1536 维 OpenAI）后，旧向量
    与新向量不能混存，也不能直接写进固定 1024 维的列。
    """
    for vec in vecs:
        if len(vec) != EMBEDDING_DIM:
            raise EmbeddingDimensionError(
                f"embedding 端点输出 {len(vec)} 维，与 pgvector 列 {EMBEDDING_DIM} 维不匹配，"
                f"需选择或配置 {EMBEDDING_DIM} 维输出后重建向量；不必重新提取正文事实"
            )


def _chapter_document(chapter_text: str, fact_summary: str | None = None) -> str:
    doc_parts = []
    if fact_summary:
        doc_parts.append(fact_summary[:500])
    doc_parts.append((chapter_text or "")[:1500])
    return "\n".join(doc_parts)


def _embedding_fact_data(fact_data: dict, novel_id: str, chapter_num: int, *, projected: bool = False, body: str | None = None) -> dict | None:
    """Use the same conservative fact projection as the text memory readers."""
    from src.models.chapter_fact import ChapterFact
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, project_semantic_fact, review_complete, is_reviewed_projection

    fact = ChapterFact.model_validate({**fact_data, "novel_id": str(novel_id), "chapter_id": chapter_num})
    # 分层抽取的轻量事实没有逐句复核，但仍是可用的作品记忆；
    # 若在这里拦掉，非关键章会整章从召回里消失。
    is_light = getattr(fact, "review_mode", "full") == "light"
    if projected:
        # Only internal source-checked readers pass this flag. Index writes
        # still compare these exact documents with the locked raw DB fact.
        if not is_reviewed_projection(fact) and not is_light:
            return None
    elif fact.memory_contract_version >= MEMORY_CONTRACT_VERSION and not review_complete(fact) and not is_light:
        return None
    elif not is_light:
        # 语义投影会按 not_reviewed 剥掉轻量事实的字段，轻量事实保持主抽取原样。
        fact = project_semantic_fact(fact)
    if body is not None and fact.memory_contract_version >= MEMORY_CONTRACT_VERSION:
        from src.services.entity_aggregator.chapter_facts import source_verified_characters
        fact.characters = source_verified_characters(fact, body)
    return fact.model_dump()


async def _current_embedding_facts(novel_id: str, *, chapter_end: int | None = None) -> dict[int, dict | None]:
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

    return {fact.chapter_id: _embedding_fact_data(fact.model_dump(), novel_id, fact.chapter_id, projected=True)
            for fact in await _load_chapter_facts(str(novel_id), chapter_end=chapter_end, verified_only=True)
            if fact.chapter_id > 0 and fact.source_digest}


async def _locked_embedding_fact(session, novel_id: str, chapter_num: int, body: str) -> dict | None:
    """Bind an index write to the current source and fact revision in its transaction."""
    from src.db.chapter_fact_store import _lock_current_source

    chapter_id = await session.scalar(select(AnalyzerChapter.id).where(
        AnalyzerChapter.novel_id == str(novel_id), AnalyzerChapter.chapter_num == chapter_num,
    ))
    if chapter_id is None or await _lock_current_source(session, str(novel_id), chapter_id, body) is None:
        raise RuntimeError("章节来源已变化，未写入过期向量")
    raw = await session.scalar(select(AnalyzerChapterFact.fact_json).where(
        AnalyzerChapterFact.novel_id == str(novel_id), AnalyzerChapterFact.chapter_id == chapter_id,
    ).with_for_update())
    if raw is None:
        return None
    data = _embedding_fact_data(raw, novel_id, chapter_num, body=body)
    if data is None or data.get("source_digest") != hashlib.sha256(body.encode("utf-8")).hexdigest():
        raise RuntimeError("当前事实尚未完成同源复核，未写入向量")
    return data


async def index_chapter(
    novel_id: str,
    chapter_num: int,
    chapter_text: str,
    fact_summary: str | None = None,
) -> None:
    """章节文本 + 事实摘要写入 pgvector（幂等 upsert）。"""
    source_digest = hashlib.sha256((chapter_text or "").encode("utf-8")).hexdigest()
    # Validate before the paid embedding call; do not keep database locks while
    # waiting for the provider. A missing fact permits only the raw source.
    async with async_session() as session:
        data = await _locked_embedding_fact(session, str(novel_id), chapter_num, chapter_text)
    summary = build_fact_summary(data, projected=True) if data is not None else None
    if fact_summary is not None and (fact_summary or None) != (summary or None):
        raise RuntimeError("章节摘要与当前事实不符，未调用向量模型")
    doc = _chapter_document(chapter_text, summary)
    vectors, space_id = await asyncio.to_thread(_embed_with_space, [doc])
    vec = vectors[0]
    async with async_session() as session:
        current = await _locked_embedding_fact(session, str(novel_id), chapter_num, chapter_text)
        if doc != _chapter_document(chapter_text, build_fact_summary(current, projected=True) if current is not None else None):
            raise RuntimeError("同源事实在向量生成期间已变化，未覆盖当前索引")
        await session.execute(
            pg_insert(AnalyzerChapterEmbedding)
            .values(
                novel_id=str(novel_id),
                chapter_num=chapter_num,
                doc=doc,
                source_digest=source_digest,
                embedding_space_id=space_id,
                embedding=vec,
            )
            .on_conflict_do_update(
                index_elements=["novel_id", "chapter_num"],
                set_={"doc": doc, "embedding": vec, "source_digest": source_digest,
                      "embedding_space_id": space_id},
            )
        )
        await session.commit()


def _entity_rows_from_fact(chapter_num: int, fact_data: dict) -> list[tuple[str, str, str, int, str]]:
    rows: list[tuple[str, str, str, int, str]] = []

    for ch in fact_data.get("characters", []):
        name = ch.get("name", "")
        if not name:
            continue
        parts = [f"人物: {name}"]
        if ch.get("appearance"):
            parts.append(f"外貌: {ch['appearance']}")
        if ch.get("abilities_gained"):
            for ab in ch["abilities_gained"]:
                parts.append(f"能力: {ab.get('name', '')} - {ab.get('description', '')}")
        if ch.get("locations_in_chapter"):
            kind = "已记录的本章实际地点" if ch.get("location_observations") is not None else "旧记录涉及地点（未核实到访）"
            parts.append(f"{kind}: {', '.join(ch['locations_in_chapter'])}")
        rows.append((f"person_{name}", name, "person", chapter_num, " | ".join(parts)))

    for loc in fact_data.get("locations", []):
        name = loc.get("name", "")
        if not name:
            continue
        parts = [f"地点: {name}", f"类型: {loc.get('type', '')}"]
        if loc.get("parent"):
            parts.append(f"上级: {loc['parent']}")
        if loc.get("description"):
            parts.append(loc["description"])
        rows.append((f"location_{name}", name, "location", chapter_num, " | ".join(parts)))

    for nc in fact_data.get("new_concepts", []):
        name = nc.get("name", "")
        if not name:
            continue
        rows.append((
            f"concept_{name}", name, "concept", chapter_num,
            f"概念: {name} - {nc.get('category', '')} - {nc.get('definition', '')}",
        ))

    org_parts: dict[str, tuple[str, list[str]]] = {}
    for oe in fact_data.get("org_events", []):
        org_name = (oe.get("org_name") or "").strip()
        if not org_name:
            continue
        org_type = oe.get("org_type", "") or ""
        desc = (oe.get("description") or "").strip()
        if org_name not in org_parts:
            org_parts[org_name] = (org_type, [desc] if desc else [])
        else:
            prev_type, descs = org_parts[org_name]
            if not prev_type and org_type:
                org_parts[org_name] = (org_type, descs)
            if desc and desc not in descs:
                descs.append(desc)

    for org_name, (org_type, descs) in org_parts.items():
        parts = [f"组织: {org_name}", f"类型: {org_type}"]
        if descs:
            parts.append("；".join(descs[:3]))
        rows.append((f"org_{org_name}", org_name, "org", chapter_num, " | ".join(parts)))

    deduped: list[tuple[str, str, str, int, str]] = []
    seen_eids: set[str] = set()
    for row in rows:
        if row[0] not in seen_eids:
            seen_eids.add(row[0])
            deduped.append(row)
    return deduped


async def _latest_entity_sources(novel_id: str, eids: set[str] | None) -> dict[str, tuple[tuple, str]]:
    """Latest verified source per relevant entity, independent of requested chapter."""
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts

    latest = {}
    for fact in await _load_chapter_facts(str(novel_id), verified_only=True):
        if fact.chapter_id <= 0 or not fact.source_digest:
            continue
        data = _embedding_fact_data(fact.model_dump(), str(novel_id), fact.chapter_id, projected=True)
        if data is None:
            continue
        for row in _entity_rows_from_fact(fact.chapter_id, data):
            if eids is None or row[0] in eids:
                latest[row[0]] = (row, fact.source_digest)
    return latest


async def index_entities_from_fact(novel_id: str, chapter_num: int, fact_data: dict, *, projected: bool = False) -> None:
    """实体描述写入 pgvector（角色/地点/概念/组织，幂等 upsert）。"""
    data = _embedding_fact_data(fact_data, str(novel_id), chapter_num, projected=projected)
    if data is None:
        raise RuntimeError("事实复核未完成，未调用向量模型")
    from src.services.foreshadowing_service import _load_source_texts
    body = (await _load_source_texts(str(novel_id), {chapter_num})).get(chapter_num)
    if not body or data.get("source_digest") != hashlib.sha256(body.encode("utf-8")).hexdigest():
        raise RuntimeError("实体来源已变化，未调用向量模型")
    data = _embedding_fact_data(data, str(novel_id), chapter_num, projected=True, body=body)
    rows = _entity_rows_from_fact(chapter_num, data)
    if not rows:
        return
    async with async_session() as session:
        current = await _locked_embedding_fact(session, str(novel_id), chapter_num, body)
        expected = {row[0]: row for row in _entity_rows_from_fact(chapter_num, current or {})}
        if any(expected.get(row[0]) != row for row in rows):
            raise RuntimeError("实体描述与当前事实不符，未调用向量模型")

    latest = await _latest_entity_sources(str(novel_id), {row[0] for row in rows})
    # 重建早章不能把实体的最新描述退回历史快照，也不为这些旧描述重复嵌入。
    rows = [row for row in rows if row[0] not in latest or latest[row[0]][0][3] <= chapter_num]
    if not rows:
        return
    async with async_session() as session:
        previous = {
            row.eid: row for row in (await session.execute(select(
                AnalyzerEntityEmbedding.eid, AnalyzerEntityEmbedding.source_chapter,
                AnalyzerEntityEmbedding.source_digest, AnalyzerEntityEmbedding.embedding_space_id,
                AnalyzerEntityEmbedding.doc,
            ).where(AnalyzerEntityEmbedding.novel_id == str(novel_id),
                    AnalyzerEntityEmbedding.eid.in_([row[0] for row in rows])))).all()
        }
    source_digest = data.get("source_digest") or None
    vecs, space_id = await asyncio.to_thread(_embed_with_space, [r[4] for r in rows])
    latest = await _latest_entity_sources(str(novel_id), {row[0] for row in rows})
    async with async_session() as session:
        current = await _locked_embedding_fact(session, str(novel_id), chapter_num, body)
        expected = {row[0]: row for row in _entity_rows_from_fact(chapter_num, current or {})}
        if any(expected.get(row[0]) != row for row in rows):
            raise RuntimeError("同源实体事实在向量生成期间已变化，未覆盖当前索引")
        for (eid, name, etype, first_ch, doc), vec in zip(rows, vecs):
            if eid in latest and latest[eid][0][3] > chapter_num:
                continue
            replace_allowed = or_(
                AnalyzerEntityEmbedding.source_chapter.is_(None),
                AnalyzerEntityEmbedding.source_chapter <= chapter_num,
            )
            prior = previous.get(eid)
            if eid in latest and latest[eid][0][3] == chapter_num and prior and (prior.source_chapter or 0) > chapter_num:
                # 先前后章来源已失效时允许回到真正的最新已验证事实；CAS保护
                # 检查后才出现的更新，避免把并发的新描述回退。
                replace_allowed = or_(replace_allowed, and_(
                    AnalyzerEntityEmbedding.source_chapter == prior.source_chapter,
                    AnalyzerEntityEmbedding.source_digest == prior.source_digest,
                    AnalyzerEntityEmbedding.embedding_space_id == prior.embedding_space_id,
                    AnalyzerEntityEmbedding.doc == prior.doc,
                ))
            await session.execute(
                pg_insert(AnalyzerEntityEmbedding)
                .values(
                    novel_id=str(novel_id),
                    eid=eid,
                    name=name,
                    type=etype,
                    first_chapter=first_ch,
                    source_chapter=chapter_num if source_digest else None,
                    source_digest=source_digest,
                    embedding_space_id=space_id,
                    doc=doc,
                    embedding=vec,
                )
                .on_conflict_do_update(
                    index_elements=["novel_id", "eid"],
                    set_={"name": name, "type": etype, "doc": doc, "embedding": vec,
                          "source_chapter": chapter_num if source_digest else None,
                          "source_digest": source_digest, "embedding_space_id": space_id},
                    where=replace_allowed,
                )
            )
        await session.commit()


async def vectors_cover_fact(novel_id: str, chapter_num: int, source_digest: str, fact_data: dict) -> bool:
    """Read-only coverage probe; does not call the embedding or text model."""
    from src.services.foreshadowing_service import _load_source_texts

    if not source_digest or fact_data.get("source_digest") != source_digest:
        return False
    fact_data = _embedding_fact_data(fact_data, str(novel_id), chapter_num)
    if fact_data is None:
        return False
    fn = await asyncio.to_thread(_get_embed_fn)
    if fn is None:
        return False
    space_id = _embedding_space_id(fn, EMBEDDING_DIM)
    texts = await _load_source_texts(str(novel_id), {chapter_num})
    body = texts.get(chapter_num)
    if not body or hashlib.sha256(body.encode("utf-8")).hexdigest() != source_digest:
        return False
    fact_data = _embedding_fact_data(fact_data, str(novel_id), chapter_num, projected=True, body=body)
    if fact_data is None:
        return False
    expected_rows = {row[0]: (row, source_digest) for row in _entity_rows_from_fact(chapter_num, fact_data)}
    for eid, latest in (await _latest_entity_sources(str(novel_id), set(expected_rows))).items():
        if latest[0][3] > chapter_num:
            expected_rows[eid] = latest
    async with async_session() as session:
        chapter = await session.get(AnalyzerChapterEmbedding, (str(novel_id), chapter_num))
        if not chapter or chapter.embedding is None or chapter.source_digest != source_digest or chapter.embedding_space_id != space_id:
            return False
        if chapter.doc != _chapter_document(body, build_fact_summary(fact_data, projected=True)):
            return False
        entities = {row.eid: row for row in (await session.execute(select(AnalyzerEntityEmbedding).where(
            AnalyzerEntityEmbedding.novel_id == str(novel_id), AnalyzerEntityEmbedding.eid.in_(expected_rows),
        ))).scalars().all()}
    for eid, (expected, digest) in expected_rows.items():
        row = entities.get(eid)
        if (not row or row.embedding is None or row.source_chapter != expected[3] or row.source_digest != digest
                or row.embedding_space_id != space_id or row.doc != expected[4]
                or row.name != expected[1] or row.type != expected[2]):
            return False
    return True


async def search_chapters(
    novel_id: str,
    query: str,
    n_results: int = 5,
    *, chapter_end: int | None = None,
) -> list[dict]:
    """章节语义检索：返回 {chapter_num, distance, document}（distance 为余弦距离）。"""
    if n_results <= 0:
        return []
    try:
        vectors, space_id = await asyncio.to_thread(_embed_with_space, [query])
        vec = vectors[0]
    except Exception:
        return []
    distance = AnalyzerChapterEmbedding.embedding.cosine_distance(vec)
    filters = [
        AnalyzerChapterEmbedding.novel_id == str(novel_id),
        AnalyzerChapterEmbedding.embedding.is_not(None),
        AnalyzerChapterEmbedding.source_digest.is_not(None),
        AnalyzerChapterEmbedding.embedding_space_id == space_id,
        or_(AnalyzerChapter.id.is_(None), AnalyzerChapter.is_excluded.is_(False)),
    ]
    if chapter_end is not None:
        filters.append(AnalyzerChapterEmbedding.chapter_num <= chapter_end)
    batch_size = n_results * 3
    statement = (select(
        AnalyzerChapterEmbedding.chapter_num, AnalyzerChapterEmbedding.doc,
        AnalyzerChapterEmbedding.source_digest, distance.label("distance"),
    ).outerjoin(AnalyzerChapter, and_(
        AnalyzerChapter.novel_id == AnalyzerChapterEmbedding.novel_id,
        AnalyzerChapter.chapter_num == AnalyzerChapterEmbedding.chapter_num,
    )).where(*filters).order_by(distance).limit(batch_size))
    from src.services.foreshadowing_service import _load_source_texts
    hits, offset, facts = [], 0, None
    while len(hits) < n_results:
        async with async_session() as session:
            rows = (await session.execute(statement.offset(offset))).all()
        if not rows:
            break
        if facts is None:
            facts = await _current_embedding_facts(str(novel_id), chapter_end=chapter_end)
        texts = await _load_source_texts(str(novel_id), {row.chapter_num for row in rows})
        hits.extend(row for row in rows if _chapter_hit_matches(row, texts, facts))
        if len(rows) < batch_size:
            break
        offset += len(rows)
    if not hits:
        return []
    # Invalid old documents can fill the nearest candidates. Page past them,
    # then recheck the small result set against fresh facts before returning.
    facts = await _current_embedding_facts(str(novel_id), chapter_end=chapter_end)
    texts = await _load_source_texts(str(novel_id), {row.chapter_num for row in hits})
    return [{"chapter_num": row.chapter_num, "distance": round(float(row.distance), 4), "document": row.doc}
            for row in hits if _chapter_hit_matches(row, texts, facts)][:n_results]


def _chapter_hit_matches(row, texts: dict[int, str], facts: dict[int, dict | None]) -> bool:
    body = texts.get(row.chapter_num)
    data = facts.get(row.chapter_num)
    return bool(body and row.source_digest == hashlib.sha256(body.encode("utf-8")).hexdigest()
                and (row.chapter_num not in facts or data is not None)
                and row.doc == _chapter_document(body, build_fact_summary(data, projected=True) if data is not None else None))


async def search_entities(
    novel_id: str,
    query: str,
    n_results: int = 10,
    entity_type: str | None = None,
    *, chapter_end: int | None = None,
) -> list[dict]:
    """实体语义检索：返回 {name, type, first_chapter, distance, document}。"""
    if n_results <= 0:
        return []
    try:
        vectors, space_id = await asyncio.to_thread(_embed_with_space, [query])
        vec = vectors[0]
    except Exception:
        return []
    distance = AnalyzerEntityEmbedding.embedding.cosine_distance(vec)
    stmt = (
        select(
            AnalyzerEntityEmbedding.eid,
            AnalyzerEntityEmbedding.name,
            AnalyzerEntityEmbedding.type,
            AnalyzerEntityEmbedding.first_chapter,
            AnalyzerEntityEmbedding.doc,
            AnalyzerEntityEmbedding.source_chapter,
            AnalyzerEntityEmbedding.source_digest,
            distance.label("distance"),
        )
        .outerjoin(AnalyzerChapter, and_(
            AnalyzerChapter.novel_id == AnalyzerEntityEmbedding.novel_id,
            AnalyzerChapter.chapter_num == AnalyzerEntityEmbedding.source_chapter,
        ))
        .where(
            AnalyzerEntityEmbedding.novel_id == str(novel_id),
            AnalyzerEntityEmbedding.embedding.is_not(None),
            AnalyzerEntityEmbedding.source_chapter.is_not(None),
            AnalyzerEntityEmbedding.source_digest.is_not(None),
            AnalyzerEntityEmbedding.embedding_space_id == space_id,
            or_(AnalyzerChapter.id.is_(None), AnalyzerChapter.is_excluded.is_(False)),
        )
        .order_by(distance)
        .limit(n_results * 3)
    )
    if entity_type:
        stmt = stmt.where(AnalyzerEntityEmbedding.type == entity_type)
    if chapter_end is not None:
        stmt = stmt.where(AnalyzerEntityEmbedding.source_chapter <= chapter_end)
    from src.services.foreshadowing_service import _load_source_texts
    hits, offset, latest = [], 0, None
    batch_size = n_results * 3
    while len(hits) < n_results:
        async with async_session() as session:
            rows = (await session.execute(stmt.offset(offset))).all()
        if not rows:
            break
        if latest is None:
            latest = await _latest_entity_sources(str(novel_id), None)
        texts = await _load_source_texts(str(novel_id), {row.source_chapter for row in rows})
        hits.extend(row for row in rows if _entity_hit_matches(row, texts, latest))
        if len(rows) < batch_size:
            break
        offset += len(rows)
    if not hits:
        return []
    latest = await _latest_entity_sources(str(novel_id), {row.eid for row in hits})
    texts = await _load_source_texts(str(novel_id), {row.source_chapter for row in hits})
    return [
        {
            "name": r.name,
            "type": r.type,
            "first_chapter": r.first_chapter,
            "distance": round(float(r.distance), 4),
            "document": r.doc,
            "source_chapter": r.source_chapter,
        }
        for r in hits if _entity_hit_matches(r, texts, latest)
    ][:n_results]


def _entity_hit_matches(row, texts: dict[int, str], latest: dict[str, tuple[tuple, str]]) -> bool:
    body = texts.get(row.source_chapter)
    expected = latest.get(row.eid)
    return bool(body and row.source_digest == hashlib.sha256(body.encode("utf-8")).hexdigest()
                and expected and expected[1] == row.source_digest and expected[0][3] == row.source_chapter
                and expected[0][4] == row.doc and expected[0][1:3] == (row.name, row.type))


async def delete_novel_collections(novel_id: str) -> None:
    """删除该作品的全部向量（章节 + 实体）。"""
    async with async_session() as session:
        await session.execute(
            sa_delete(AnalyzerChapterEmbedding).where(
                AnalyzerChapterEmbedding.novel_id == str(novel_id)
            )
        )
        await session.execute(
            sa_delete(AnalyzerEntityEmbedding).where(
                AnalyzerEntityEmbedding.novel_id == str(novel_id)
            )
        )
        await session.commit()


async def rebuild_vectors_from_facts(
    novel_id: str, *, chapter_start: int = 1, chapter_end: int | None = None,
) -> dict[str, int]:
    """Rebuild the active embedding space from verified facts; no text LLM calls."""
    from src.services.entity_aggregator.chapter_facts import _load_chapter_facts
    from src.services.foreshadowing_service import _load_source_texts

    facts = await _load_chapter_facts(str(novel_id), verified_only=True)
    eligible = [fact for fact in facts if fact.chapter_id >= chapter_start
                and (chapter_end is None or fact.chapter_id <= chapter_end)]
    texts = await _load_source_texts(str(novel_id), {fact.chapter_id for fact in eligible})
    indexed = 0
    skipped = 0
    requested_entities: set[str] = set()
    for fact in eligible:
        text = texts.get(fact.chapter_id)
        if not text or not fact.source_digest or fact.source_digest != hashlib.sha256(text.encode("utf-8")).hexdigest():
            skipped += 1
            continue
        data = fact.model_dump()
        await index_chapter(str(novel_id), fact.chapter_id, text, build_fact_summary(data, projected=True))
        requested_entities.update(row[0] for row in _entity_rows_from_fact(fact.chapter_id, data))
        indexed += 1
    latest = await _latest_entity_sources(str(novel_id), requested_entities)
    for fact in facts:
        eids = {eid for eid, (row, _) in latest.items() if row[3] == fact.chapter_id}
        if not eids:
            continue
        data = fact.model_dump()
        for array, prefix, name_key in (
            ("characters", "person_", "name"), ("locations", "location_", "name"),
            ("new_concepts", "concept_", "name"), ("org_events", "org_", "org_name"),
        ):
            data[array] = [item for item in data.get(array, []) if f"{prefix}{item.get(name_key, '')}" in eids]
        await index_entities_from_fact(str(novel_id), fact.chapter_id, data, projected=True)
    return {"indexed_chapters": indexed, "skipped_unverified_chapters": skipped}


async def delete_chapter_vectors(
    novel_id: str, chapter_num: int, *, expected_source_digest: str | None = None,
) -> None:
    """移除空章向量，并清掉全书事实已不再引用的实体向量。"""
    from src.db import chapter_fact_store

    # Observe candidates before the fact-ledger read. New entity IDs appearing
    # after that snapshot are never candidates for this cleanup pass.
    async with async_session() as session:
        previous = (await session.execute(select(
            AnalyzerEntityEmbedding.eid, AnalyzerEntityEmbedding.doc,
            AnalyzerEntityEmbedding.source_chapter, AnalyzerEntityEmbedding.source_digest,
            AnalyzerEntityEmbedding.embedding_space_id,
        ).where(AnalyzerEntityEmbedding.novel_id == str(novel_id)))).all()
    valid_eids: set[str] = set()
    for row in await chapter_fact_store.get_all_chapter_facts(str(novel_id)):
        fact = row.get("fact") or {}
        for key, prefix, name_key in (
            ("characters", "person_", "name"),
            ("locations", "location_", "name"),
            ("new_concepts", "concept_", "name"),
            ("org_events", "org_", "org_name"),
        ):
            valid_eids.update(
                f"{prefix}{name}"
                for item in fact.get(key, [])
                if (name := item.get(name_key))
            )

    async with async_session() as session:
        if expected_source_digest is not None:
            from src.db import main_app_bridge
            source = (await session.execute(select(AnalyzerChapter.content).where(
                AnalyzerChapter.novel_id == str(novel_id), AnalyzerChapter.chapter_num == chapter_num,
            ).with_for_update())).first()
            if source is None:
                return
            story_id = main_app_bridge.to_main_story_id(str(novel_id))
            if story_id is None:
                live = source.content or ""
            else:
                from shared.models.chapter import Chapter
                current = (await session.execute(select(Chapter.novel_content).where(
                    Chapter.story_id == story_id, Chapter.chapter_number == chapter_num,
                ).with_for_update())).first()
                if current is None:
                    return
                live = main_app_bridge.html_to_plain(current.novel_content)
            if hashlib.sha256(live.encode("utf-8")).hexdigest() != expected_source_digest:
                return
        await session.execute(
            sa_delete(AnalyzerChapterEmbedding).where(
                AnalyzerChapterEmbedding.novel_id == str(novel_id),
                AnalyzerChapterEmbedding.chapter_num == chapter_num,
            )
        )
        arrays = {"person": ("characters", "name"), "location": ("locations", "name"),
                  "concept": ("new_concepts", "name"), "org": ("org_events", "org_name")}
        for prior in previous:
            if prior.eid in valid_eids:
                continue
            conditions = [
                AnalyzerEntityEmbedding.novel_id == str(novel_id), AnalyzerEntityEmbedding.eid == prior.eid,
                AnalyzerEntityEmbedding.doc == prior.doc,
                AnalyzerEntityEmbedding.source_chapter.is_not_distinct_from(prior.source_chapter),
                AnalyzerEntityEmbedding.source_digest.is_not_distinct_from(prior.source_digest),
                AnalyzerEntityEmbedding.embedding_space_id.is_not_distinct_from(prior.embedding_space_id),
            ]
            prefix, _, name = prior.eid.partition("_")
            if prefix in arrays:
                array, key = arrays[prefix]
                # A new fact can make an unchanged old document current again.
                # Recheck references in the DELETE statement's fresh snapshot,
                # rather than deleting solely from the earlier Python ID set.
                referenced = select(1).where(
                    AnalyzerChapterFact.novel_id == str(novel_id),
                    AnalyzerChapterFact.fact_json[array].op("@>")([{key: name}]),
                ).exists()
                conditions.append(~referenced)
            await session.execute(sa_delete(AnalyzerEntityEmbedding).where(*conditions))
        await session.commit()


def build_fact_summary(fact_data: dict, *, projected: bool = False) -> str:
    """Build a text summary of a ChapterFact for embedding."""
    fact_data = _embedding_fact_data(fact_data, str(fact_data.get("novel_id") or ""), fact_data.get("chapter_id") or 0, projected=projected)
    if fact_data is None:
        return ""
    parts: list[str] = []

    present = fact_data.get("present_characters")
    if isinstance(present, list):
        parts.extend(f"人物{name}在场" for name in present if name)
    else:
        # 旧事实没有区分提及和在场，不能把被回忆/转述的角色写成出场。
        parts.extend(f"涉及人物{ch.get('name', '')}" for ch in fact_data.get("characters", []))

    parts.extend(f"本章未实名参与者「{person['name']}」" for person in fact_data.get("local_participants", [])
                 if person.get("name"))

    frames = {"current": "当前叙事", "flashback": "回忆", "reported": "转述",
              "dream": "梦境或想象", "planned": "计划", "unknown": "时层未明"}
    for evt in fact_data.get("events", []):
        summary = evt.get("summary", "")
        if summary:
            context = [frames.get(evt.get("narrative_frame"), "时层未明")]
            context.append(f"执行者：{evt['actor']}" if evt.get("actor") else "执行者未单独归属")
            participants = sorted(set(evt.get("participants") or []))
            if participants:
                context.append(f"涉及：{'、'.join(participants)}")
            if evt.get("location"):
                context.append(f"地点：{evt['location']}")
            parts.append(f"（{'；'.join(context)}）{summary}")

    for rel in fact_data.get("relationships", []):
        parts.append(f"{rel.get('person_a', '')}与{rel.get('person_b', '')}的关系: {rel.get('relation_type', '')}")

    for nc in fact_data.get("new_concepts", []):
        parts.append(f"概念「{nc.get('name', '')}」: {nc.get('definition', '')[:50]}")

    return " | ".join(parts)
