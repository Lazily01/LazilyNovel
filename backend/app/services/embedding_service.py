"""Embedding 服务：为知识图谱提供文本向量化能力。

设计目标（一劳永逸）：
- 本地优先：默认用 BGE-M3（中文/多语言/长文本最佳，离线可跑，零 API 成本）
- API 可选：可配置 OpenAI 兼容的 embedding 端点（如 text-embedding-3、硅基流动 bge-m3）
- 与聊天模型解耦：聊天端点（如小米 mimo）没有 /embeddings 接口，绝不复用

两种实现都遵循 Graphiti 的 EmbedderClient 接口（create / create_batch）。
"""
from __future__ import annotations

import asyncio
from collections.abc import Iterable

from graphiti_core.embedder.client import EmbedderClient, EmbedderConfig

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("services.embedding")


class LocalBGEEmbedder(EmbedderClient):
    """本地 BGE-M3 嵌入器。

    用 sentence-transformers 加载模型，模型在进程内常驻（单例）。
    BGE-M3 对中文小说语义召回最佳，维度 1024。
    CPU 也能跑，但 GPU/MPS 更快；首次加载会自动下载模型权重。
    """

    _model = None  # 类级单例，避免重复加载（模型约 2GB）

    def __init__(self, model_name: str, embedding_dim: int):
        self.model_name = model_name
        self.config = EmbedderConfig(embedding_dim=embedding_dim)

    @classmethod
    def _get_model(cls, model_name: str):
        if cls._model is None:
            from sentence_transformers import SentenceTransformer

            logger.info("加载本地 embedding 模型: %s（首次会下载，请稍候）", model_name)
            cls._model = SentenceTransformer(model_name)
            logger.info("本地 embedding 模型加载完成")
        return cls._model

    def _encode_sync(self, texts: list[str]) -> list[list[float]]:
        """同步编码（在线程池中执行，避免阻塞事件循环）。"""
        model = self._get_model(self.model_name)
        # normalize=True 让向量归一化，便于余弦相似度检索
        vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return [v.tolist() for v in vectors]

    async def create(
        self, input_data: str | list[str] | Iterable[int] | Iterable[Iterable[int]]
    ) -> list[float]:
        text = input_data if isinstance(input_data, str) else str(input_data)
        vectors = await asyncio.to_thread(self._encode_sync, [text])
        return vectors[0]

    async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
        if not input_data_list:
            return []
        return await asyncio.to_thread(self._encode_sync, input_data_list)


class OllamaEmbedder(EmbedderClient):
    """Ollama embedding 适配器。

    调用 Ollama 的 /api/embeddings 接口，无需本地下载 2GB 模型权重。
    Ollama 管理模型生命周期（下载/加载/卸载）。
    BGE-M3 维度 1024。
    """

    def __init__(self, model: str = "bge-m3", base_url: str = "http://localhost:11434"):
        self.model = model
        self.base_url = base_url
        self.config = EmbedderConfig(embedding_dim=1024)

    async def create(
        self, input_data: str | list[str] | Iterable[int] | Iterable[Iterable[int]]
    ) -> list[float]:
        text = input_data if isinstance(input_data, str) else str(input_data)
        import httpx
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{self.base_url}/api/embeddings",
                json={"model": self.model, "prompt": text},
            )
            resp.raise_for_status()
            return resp.json()["embedding"]

    async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
        if not input_data_list:
            return []
        results = []
        for text in input_data_list:
            emb = await self.create(text)
            results.append(emb)
        return results


def build_embedder_auto() -> EmbedderClient:
    """按 embedding_provider 配置构建 embedder。不做自动检测。"""
    provider = settings.embedding_provider

    if provider == "ollama":
        logger.info("使用 Ollama embedding: %s", settings.embedding_ollama_model)
        return OllamaEmbedder(model=settings.embedding_ollama_model)

    if provider == "api":
        if not settings.embedding_api_base_url or not settings.embedding_api_key:
            raise ValueError("embedding_provider=api 但未配置 embedding_api_base_url / embedding_api_key")
        from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
        config = OpenAIEmbedderConfig(
            api_key=settings.embedding_api_key,
            base_url=settings.embedding_api_base_url,
            embedding_model=settings.embedding_api_model,
            embedding_dim=settings.embedding_dim,
        )
        logger.info("使用远程 embedding API: %s / %s", settings.embedding_api_base_url, settings.embedding_api_model)
        return OpenAIEmbedder(config=config)

    # provider == "local"
    logger.info("使用本地 embedding 模型: %s", settings.embedding_local_model)
    return LocalBGEEmbedder(
        model_name=settings.embedding_local_model,
        embedding_dim=settings.embedding_dim,
    )


def build_embedder_from_endpoint(
    *, base_url: str, api_key: str, model: str, embedding_dim: int | None = None
) -> EmbedderClient:
    """用 UI 配置的 embedding 端点（LLMEndpoint kind=embedding）构建 embedder。

    自动识别：Ollama（localhost:11434）用原生 /api/embeddings，其余用 OpenAI 兼容接口。
    """
    # Ollama 检测：localhost:11434
    if "11434" in base_url and ("localhost" in base_url or "127.0.0.1" in base_url):
        logger.info("检测到 Ollama embedding 端点: %s / %s", base_url, model)
        return OllamaEmbedder(model=model, base_url=base_url.rstrip("/"))

    from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig

    dim = embedding_dim or 1024
    config = OpenAIEmbedderConfig(
        api_key=api_key,
        base_url=base_url,
        embedding_model=model,
        embedding_dim=dim,
    )
    logger.info("使用 UI 配置的 embedding 端点: %s / %s (dim=%s)", base_url, model, dim)
    return OpenAIEmbedder(config=config)
