"""Embedding service: pgvector (Postgres) + semantic search.

向量存储统一到主应用 Postgres（pgvector 扩展，表由 Alembic 迁移
a7f3e9d2c1b5 创建），ChromaDB 已退役。

Embedding 来源优先级：
1. 主应用「AI 模型设置」里激活的 embedding 端点（Ollama / OpenAI 兼容）
2. 本地 Ollama bge-m3
两者都没有时调用方自行降级（抛 RuntimeError，pipeline 会 warning 跳过）。
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging
from typing import Any

import httpx
from sqlalchemy import delete as sa_delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from shared.models.analyzer import AnalyzerChapterEmbedding, AnalyzerEntityEmbedding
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


def _embed_texts(texts: list[str]) -> list[list[float]]:
    fn = _get_embed_fn()
    if fn is None:
        raise RuntimeError("no embedding endpoint configured")
    return fn(texts)


def _guard_embedding_dims(vecs: list[list[float]]) -> None:
    """写入 pgvector 前校验维度：不一致即业务错误，要求重建索引。

    切换 embedding 模型（如 1024 维 bge-m3 → 1536 维 OpenAI）后，旧向量
    与新向量不能混存，也不能直接写进固定 1024 维的列。
    """
    for vec in vecs:
        if len(vec) != EMBEDDING_DIM:
            raise EmbeddingDimensionError(
                f"embedding 端点输出 {len(vec)} 维，与 pgvector 列 {EMBEDDING_DIM} 维不匹配，"
                "需切换回原 embedding 模型或重建向量索引（重新分析章节）"
            )


async def index_chapter(
    novel_id: str,
    chapter_num: int,
    chapter_text: str,
    fact_summary: str | None = None,
) -> None:
    """章节文本 + 事实摘要写入 pgvector（幂等 upsert）。"""
    doc_parts = []
    if fact_summary:
        doc_parts.append(fact_summary[:500])
    doc_parts.append((chapter_text or "")[:1500])
    doc = "\n".join(doc_parts)
    vec = _embed_texts([doc])[0]
    _guard_embedding_dims([vec])
    async with async_session() as session:
        await session.execute(
            pg_insert(AnalyzerChapterEmbedding)
            .values(
                novel_id=str(novel_id),
                chapter_num=chapter_num,
                doc=doc,
                embedding=vec,
            )
            .on_conflict_do_update(
                index_elements=["novel_id", "chapter_num"],
                set_={"doc": doc, "embedding": vec},
            )
        )
        await session.commit()


async def index_entities_from_fact(novel_id: str, chapter_num: int, fact_data: dict) -> None:
    """实体描述写入 pgvector（角色/地点/概念/组织，幂等 upsert）。"""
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
            parts.append(f"出现地点: {', '.join(ch['locations_in_chapter'])}")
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

    for oe in fact_data.get("org_events", []):
        org_name = oe.get("org_name", "")
        if not org_name:
            continue
        parts = [f"组织: {org_name}", f"类型: {oe.get('org_type', '')}"]
        if oe.get("description"):
            parts.append(oe["description"])
        rows.append((f"org_{org_name}", org_name, "org", chapter_num, " | ".join(parts)))

    if not rows:
        return

    vecs = _embed_texts([r[4] for r in rows])
    _guard_embedding_dims(vecs)
    async with async_session() as session:
        for (eid, name, etype, first_ch, doc), vec in zip(rows, vecs):
            await session.execute(
                pg_insert(AnalyzerEntityEmbedding)
                .values(
                    novel_id=str(novel_id),
                    eid=eid,
                    name=name,
                    type=etype,
                    first_chapter=first_ch,
                    doc=doc,
                    embedding=vec,
                )
                .on_conflict_do_update(
                    index_elements=["novel_id", "eid"],
                    set_={"doc": doc, "embedding": vec},
                )
            )
        await session.commit()


async def search_chapters(
    novel_id: str,
    query: str,
    n_results: int = 5,
) -> list[dict]:
    """章节语义检索：返回 {chapter_num, distance, document}（distance 为余弦距离）。"""
    try:
        vec = _embed_texts([query])[0]
    except Exception:
        return []
    distance = AnalyzerChapterEmbedding.embedding.cosine_distance(vec)
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    AnalyzerChapterEmbedding.chapter_num,
                    AnalyzerChapterEmbedding.doc,
                    distance.label("distance"),
                )
                .where(
                    AnalyzerChapterEmbedding.novel_id == str(novel_id),
                    AnalyzerChapterEmbedding.embedding.is_not(None),
                )
                .order_by(distance)
                .limit(n_results)
            )
        ).all()
    return [
        {"chapter_num": r.chapter_num, "distance": round(float(r.distance), 4), "document": r.doc}
        for r in rows
    ]


async def search_entities(
    novel_id: str,
    query: str,
    n_results: int = 10,
    entity_type: str | None = None,
) -> list[dict]:
    """实体语义检索：返回 {name, type, first_chapter, distance, document}。"""
    try:
        vec = _embed_texts([query])[0]
    except Exception:
        return []
    distance = AnalyzerEntityEmbedding.embedding.cosine_distance(vec)
    stmt = (
        select(
            AnalyzerEntityEmbedding.name,
            AnalyzerEntityEmbedding.type,
            AnalyzerEntityEmbedding.first_chapter,
            AnalyzerEntityEmbedding.doc,
            distance.label("distance"),
        )
        .where(
            AnalyzerEntityEmbedding.novel_id == str(novel_id),
            AnalyzerEntityEmbedding.embedding.is_not(None),
        )
        .order_by(distance)
        .limit(n_results)
    )
    if entity_type:
        stmt = stmt.where(AnalyzerEntityEmbedding.type == entity_type)
    async with async_session() as session:
        rows = (await session.execute(stmt)).all()
    return [
        {
            "name": r.name,
            "type": r.type,
            "first_chapter": r.first_chapter,
            "distance": round(float(r.distance), 4),
            "document": r.doc,
        }
        for r in rows
    ]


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


async def delete_chapter_vectors(novel_id: str, chapter_num: int) -> None:
    """移除空章向量，并清掉全书事实已不再引用的实体向量。"""
    from src.db import chapter_fact_store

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
        await session.execute(
            sa_delete(AnalyzerChapterEmbedding).where(
                AnalyzerChapterEmbedding.novel_id == str(novel_id),
                AnalyzerChapterEmbedding.chapter_num == chapter_num,
            )
        )
        orphan_query = sa_delete(AnalyzerEntityEmbedding).where(
            AnalyzerEntityEmbedding.novel_id == str(novel_id),
        )
        if valid_eids:
            orphan_query = orphan_query.where(AnalyzerEntityEmbedding.eid.not_in(valid_eids))
        await session.execute(orphan_query)
        await session.commit()


def build_fact_summary(fact_data: dict) -> str:
    """Build a text summary of a ChapterFact for embedding."""
    parts: list[str] = []

    for ch in fact_data.get("characters", []):
        parts.append(f"人物{ch.get('name', '')}出场")

    for evt in fact_data.get("events", []):
        summary = evt.get("summary", "")
        if summary:
            parts.append(summary)

    for rel in fact_data.get("relationships", []):
        parts.append(f"{rel.get('person_a', '')}与{rel.get('person_b', '')}的关系: {rel.get('relation_type', '')}")

    for nc in fact_data.get("new_concepts", []):
        parts.append(f"概念「{nc.get('name', '')}」: {nc.get('definition', '')[:50]}")

    return " | ".join(parts)
