"""Embedding service: ChromaDB + semantic search.

Uses BGE-base-zh-v1.5 (via sentence_transformers) when available,
falls back to ChromaDB's built-in ONNX model (all-MiniLM-L6-v2) for
desktop/PyInstaller builds where torch is not bundled.
"""

import logging
import os
import sys
from typing import Any

import httpx
import chromadb

from src.infra.config import CHROMA_DIR, EMBEDDING_MODEL, OLLAMA_BASE_URL

logger = logging.getLogger(__name__)

# Module-level singletons
_client: chromadb.ClientAPI | None = None
_embed_fn: Any = None


def invalidate_embedding_fn() -> None:
    """主应用 embedding 端点变化后调用，下次取嵌入函数时重建。

    注意：已建 Chroma collection 绑定旧向量空间（维度/语义），
    切换 embedding 模型后需重新分析章节以重建向量索引。
    """
    global _embed_fn
    _embed_fn = None


def _get_client() -> chromadb.ClientAPI:
    global _client
    if _client is None:
        _client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    return _client


class _ApiEmbeddingFunction:
    """ChromaDB embedding function backed by the main app's active embedding
    endpoint (「AI 模型设置」里配的 embedding 类型端点)。

    兼容两种端点形态：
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

    def embed_query(self, query: str = "", input: str | list[str] | None = None, **kwargs) -> list[list[float]]:
        q = input if input is not None else query
        if isinstance(q, list):
            q = q[0] if q else ""
        return self([q])

    def name(self) -> str:
        return f"api-{self.model}"


class _OllamaEmbeddingFunction:
    """ChromaDB embedding function backed by local Ollama (bge-m3).

    Uses the /api/embed endpoint so all embeddings run on the user's local
    Ollama (multilingual bge-m3, 1024-dim) instead of falling back to the
    weak English ONNX MiniLM model. No torch/GPU memory overhead.
    """

    def __init__(self, model: str = "bge-m3", base_url: str = OLLAMA_BASE_URL):
        self.model = model
        self.base_url = base_url.rstrip("/")

    def __call__(self, input: list[str]) -> list[list[float]]:
        # Ollama /api/embed accepts a batch, but keep chunks modest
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

    def embed_query(self, query: str = "", input: str | list[str] | None = None, **kwargs) -> list[list[float]]:
        """ChromaDB query-time entry point.

        Chroma passes the query as either a bare string or a one-element list
        via `input=...` depending on version. Normalize both to a single string
        and return a one-element list-of-vectors, which is what Chroma expects
        from embed_query.
        """
        q = input if input is not None else query
        if isinstance(q, list):
            q = q[0] if q else ""
        return self([q])

    def name(self) -> str:
        return f"ollama-{self.model}"


def _get_embed_fn() -> Any:
    global _embed_fn
    if _embed_fn is not None:
        return _embed_fn

    # 最高优先：主应用「AI 模型设置」里激活的 embedding 端点（与文本模型同一入口）。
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

    # 降级：本地 Ollama bge-m3 — best quality, zero extra RAM/GPU.
    try:
        with httpx.Client(timeout=5) as client:
            tags = client.get(f"{OLLAMA_BASE_URL}/api/tags")
            tags.raise_for_status()
            models = {m.get("name", "") for m in tags.json().get("models", [])}
        if any("bge-m3" in m for m in models):
            _embed_fn = _OllamaEmbeddingFunction(model="bge-m3")
            logger.info("Embedding: local Ollama bge-m3")
            return _embed_fn
        logger.info("Ollama bge-m3 not installed, falling back")
    except Exception as e:
        logger.warning("Ollama embed unavailable (%s), falling back", e)

    # Try sentence_transformers (best quality for Chinese, needs torch)
    try:
        # Force offline mode when available
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

        from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

        device = "mps" if sys.platform == "darwin" else "cpu"
        _embed_fn = SentenceTransformerEmbeddingFunction(
            model_name=EMBEDDING_MODEL,
            device=device,
        )
        logger.info("Embedding: sentence_transformers (%s, device=%s)", EMBEDDING_MODEL, device)
        return _embed_fn
    except Exception:
        pass

    # Fallback: ChromaDB built-in ONNX model (no torch needed)
    from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

    _embed_fn = ONNXMiniLM_L6_V2()
    logger.info("Embedding: ONNX fallback (all-MiniLM-L6-v2)")
    return _embed_fn


def _chapters_collection(novel_id: str) -> chromadb.Collection:
    """Get or create the chapters collection for a novel."""
    return _get_client().get_or_create_collection(
        name=f"{novel_id}_chapters",
        embedding_function=_get_embed_fn(),
        metadata={"hnsw:space": "cosine"},
    )


def _entities_collection(novel_id: str) -> chromadb.Collection:
    """Get or create the entities collection for a novel."""
    return _get_client().get_or_create_collection(
        name=f"{novel_id}_entities",
        embedding_function=_get_embed_fn(),
        metadata={"hnsw:space": "cosine"},
    )


def index_chapter(
    novel_id: str,
    chapter_num: int,
    chapter_text: str,
    fact_summary: str | None = None,
) -> None:
    """Index a chapter's text and fact summary into ChromaDB.

    Called after ChapterFact extraction completes for a chapter.
    The chapter text is chunked if too long (ChromaDB has limits).
    """
    col = _chapters_collection(novel_id)

    # Build document: combine fact summary + chapter text excerpt
    # Keep under ~2000 chars for embedding quality
    doc_parts = []
    if fact_summary:
        doc_parts.append(fact_summary[:500])
    doc_parts.append(chapter_text[:1500])
    doc = "\n".join(doc_parts)

    doc_id = f"ch_{chapter_num}"

    # Upsert (handles re-analysis)
    col.upsert(
        ids=[doc_id],
        documents=[doc],
        metadatas=[{"chapter_num": chapter_num, "novel_id": novel_id}],
    )


def index_entities_from_fact(novel_id: str, chapter_num: int, fact_data: dict) -> None:
    """Index entity descriptions from a ChapterFact into ChromaDB.

    Only indexes new or updated entity descriptions.
    """
    col = _entities_collection(novel_id)
    ids: list[str] = []
    docs: list[str] = []
    metas: list[dict] = []

    # Characters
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
        doc = " | ".join(parts)
        ids.append(f"person_{name}")
        docs.append(doc)
        metas.append({"name": name, "type": "person", "first_chapter": chapter_num})

    # Locations
    for loc in fact_data.get("locations", []):
        name = loc.get("name", "")
        if not name:
            continue
        parts = [f"地点: {name}", f"类型: {loc.get('type', '')}"]
        if loc.get("parent"):
            parts.append(f"上级: {loc['parent']}")
        if loc.get("description"):
            parts.append(loc["description"])
        doc = " | ".join(parts)
        ids.append(f"location_{name}")
        docs.append(doc)
        metas.append({"name": name, "type": "location", "first_chapter": chapter_num})

    # Concepts
    for nc in fact_data.get("new_concepts", []):
        name = nc.get("name", "")
        if not name:
            continue
        doc = f"概念: {name} - {nc.get('category', '')} - {nc.get('definition', '')}"
        ids.append(f"concept_{name}")
        docs.append(doc)
        metas.append({"name": name, "type": "concept", "first_chapter": chapter_num})

    # Organizations
    for oe in fact_data.get("org_events", []):
        org_name = oe.get("org_name", "")
        if not org_name:
            continue
        parts = [f"组织: {org_name}", f"类型: {oe.get('org_type', '')}"]
        if oe.get("description"):
            parts.append(oe["description"])
        doc = " | ".join(parts)
        eid = f"org_{org_name}"
        if eid not in ids:
            ids.append(eid)
            docs.append(doc)
            metas.append({"name": org_name, "type": "org", "first_chapter": chapter_num})

    if ids:
        col.upsert(ids=ids, documents=docs, metadatas=metas)


def search_chapters(
    novel_id: str,
    query: str,
    n_results: int = 5,
) -> list[dict]:
    """Semantic search across chapter embeddings.

    Returns list of {chapter_num, distance, document} dicts.
    """
    col = _chapters_collection(novel_id)
    if col.count() == 0:
        return []

    results = col.query(
        query_texts=[query],
        n_results=min(n_results, col.count()),
    )

    matches: list[dict] = []
    if results and results["ids"] and results["ids"][0]:
        for i, doc_id in enumerate(results["ids"][0]):
            meta = results["metadatas"][0][i] if results["metadatas"] else {}
            matches.append({
                "chapter_num": meta.get("chapter_num", 0),
                "distance": results["distances"][0][i] if results["distances"] else 0,
                "document": results["documents"][0][i] if results["documents"] else "",
            })

    return matches


def search_entities(
    novel_id: str,
    query: str,
    n_results: int = 10,
    entity_type: str | None = None,
) -> list[dict]:
    """Semantic search across entity embeddings.

    Returns list of {name, type, first_chapter, distance, document} dicts.
    """
    col = _entities_collection(novel_id)
    if col.count() == 0:
        return []

    where_filter = {"type": entity_type} if entity_type else None
    results = col.query(
        query_texts=[query],
        n_results=min(n_results, col.count()),
        where=where_filter,
    )

    matches: list[dict] = []
    if results and results["ids"] and results["ids"][0]:
        for i, doc_id in enumerate(results["ids"][0]):
            meta = results["metadatas"][0][i] if results["metadatas"] else {}
            matches.append({
                "name": meta.get("name", ""),
                "type": meta.get("type", ""),
                "first_chapter": meta.get("first_chapter", 0),
                "distance": results["distances"][0][i] if results["distances"] else 0,
                "document": results["documents"][0][i] if results["documents"] else "",
            })

    return matches


def delete_novel_collections(novel_id: str) -> None:
    """Delete all ChromaDB collections for a novel."""
    client = _get_client()
    for suffix in ("_chapters", "_entities"):
        name = f"{novel_id}{suffix}"
        try:
            client.delete_collection(name)
        except Exception:
            pass  # Collection may not exist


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
