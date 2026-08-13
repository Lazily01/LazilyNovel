"""Graphiti 客户端单例管理。

从 novel_graph_service.py 拆出。负责 Graphiti 实例的创建、初始化、关闭，
以及 cross_encoder reranker 可用性探测。
"""
from __future__ import annotations

import asyncio

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("services.novel_graph")

_graphiti_instance = None
# 保护 _graphiti_instance 的首次初始化路径。
# 没有锁时的问题：两个并发请求同时读到 _graphiti_instance is None，会各自跑一次
# Graphiti() + build_indices_and_constraints()，导致 Neo4j 端被双初始化（索引/约束
# 重复创建），并占双倍 LLM 资源。加锁后第二个调用者会等第一个初始化完，直接复用同一实例。
_graphiti_init_lock = asyncio.Lock()
# cross_encoder reranker 是否可用（部分端点 /rerank 响应格式不兼容，
# 首次调用报 zip 长度错误时置 False，检索回退 rrf）
_cross_encoder_available = True


def is_cross_encoder_available() -> bool:
    """cross_encoder reranker 当前是否可用（graph_search 模块读取）。"""
    return _cross_encoder_available


def set_cross_encoder_available(value: bool) -> None:
    """设置 cross_encoder 可用性（graphiti 初始化 / 检索降级时写入）。"""
    global _cross_encoder_available
    _cross_encoder_available = value


async def get_graphiti():
    """获取或创建 Graphiti 单例。Neo4j 不可用时返回 None。

    使用 double-check 模式：
    1. 快路径：无锁读 _graphiti_instance，已初始化直接返回（绝大多数调用走这里）
    2. 慢路径：加锁后再次检查（防止两个并发都进入初始化分支）
    """
    global _graphiti_instance
    if not settings.graphiti_enabled:
        return None
    if _graphiti_instance is not None:
        return _graphiti_instance

    async with _graphiti_init_lock:
        # 锁内 double-check：可能上一个等锁的请求已经初始化好了
        if _graphiti_instance is not None:
            return _graphiti_instance

        graphiti = None
        try:
            from graphiti_core import Graphiti
            from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
            from graphiti_core.llm_client.config import LLMConfig

            # 用后端已配置的 LLM 端点作为 Graphiti 的 LLM
            from app.services import llm_endpoint_service
            from app.services.graphiti_compat import ChatCompletionsClient
            from app.core.database import SessionLocal

            db = SessionLocal()
            try:
                from app.models.llm_endpoint import LLMEndpoint, LLMEndpointKind
                ep = db.query(LLMEndpoint).filter(
                    LLMEndpoint.is_active == True,  # noqa: E712
                    LLMEndpoint.kind == LLMEndpointKind.text
                ).first()
                if not ep:
                    logger.warning("未找到活跃的文本端点，Graphiti 无法初始化")
                    return None

                api_key = llm_endpoint_service.decode_api_key(ep)

                # Graphiti 的提取客户端只支持 OpenAI 兼容协议
                if getattr(ep, "protocol", "openai") == "anthropic":
                    logger.warning(
                        "当前激活的文本端点「%s」使用 Anthropic 原生协议，"
                        "Graphiti 图谱构建需要 OpenAI 兼容端点，可能无法正常工作",
                        ep.name,
                    )

                llm_config = LLMConfig(
                    api_key=api_key,
                    model=ep.model,
                    base_url=ep.base_url,
                    small_model=ep.model,  # 避免回退到 Graphiti 默认的 gpt-4.1-nano
                )
                # 提取模式默认 json_object（兼容所有模型）：json_schema 需要
                # 模型显式支持 response_format json_schema（豆包/GLM 等不支持），
                # 会导致灌入全部失败。UI 可选 json_schema 提升质量。
                extraction_mode = getattr(ep, "extraction_mode", "json_object") or "json_object"
                llm_client = ChatCompletionsClient(config=llm_config, extraction_mode=extraction_mode)
                logger.info("Graphiti 提取模式: %s", extraction_mode)

                # Embedding：优先 UI 端点 > Ollama > 本地 BGE-M3
                from app.services.embedding_service import build_embedder_auto, build_embedder_from_endpoint
                emb_ep = db.query(LLMEndpoint).filter(
                    LLMEndpoint.is_active == True,  # noqa: E712
                    LLMEndpoint.kind == LLMEndpointKind.embedding
                ).first()
                if emb_ep:
                    try:
                        emb_api_key = llm_endpoint_service.decode_api_key(emb_ep)
                        embedder = build_embedder_from_endpoint(
                            base_url=emb_ep.base_url,
                            api_key=emb_api_key,
                            model=emb_ep.model,
                        )
                        # 活跃不等于可用：远程 embedding 配置失效时，Graphiti
                        # 会在每个实体检索阶段反复超时。初始化时做一次短探测，
                        # 失败立即回退本机 Ollama bge-m3，避免整章跑到一半归零。
                        await asyncio.wait_for(embedder.create("图谱连接测试"), timeout=10)
                    except Exception as e:
                        logger.warning(
                            "UI embedding 端点不可用，回退本地配置: %s",
                            e,
                        )
                        embedder = build_embedder_auto()
                else:
                    embedder = build_embedder_auto()

                # reranker 仅在检索时使用，复用聊天模型；灌入阶段不触发。
                # OpenAIRerankerClient 硬编码 logprobs/logit_bias 参数，
                # 推理模型（DeepSeek-R1 等）不支持会 400 + 重试风暴--
                # 构造后必须用极小探测请求验证当前模型可用，失败则禁用（回退 rrf）。
                cross_encoder = None
                set_cross_encoder_available(False)
                try:
                    probe = OpenAIRerankerClient(config=llm_config)
                    # 探测：单个短段落请求，验证模型接受 reranker 参数
                    await asyncio.wait_for(probe.rank("测试", ["这是测试段落"]), timeout=10)
                    cross_encoder = probe
                    set_cross_encoder_available(True)
                    logger.info("cross_encoder 探测通过，检索使用重排序")
                except Exception as e:
                    logger.warning(
                        "cross_encoder 探测失败（模型可能不支持 reranker 参数），检索将回退 rrf: %s",
                        e,
                    )
                    # Graphiti 不接受 cross_encoder=None：构造时会自己创建
                    # 默认 OpenAIRerankerClient（无 api_key → Missing credentials 崩溃）。
                    # 探测失败也传带 config 的实例；检索侧靠
                    # is_cross_encoder_available() 降级 rrf，不会真正调用 rank。
                    try:
                        cross_encoder = OpenAIRerankerClient(config=llm_config)
                    except Exception:
                        cross_encoder = None
            finally:
                db.close()

            graphiti = Graphiti(
                uri=settings.neo4j_uri,
                user=settings.neo4j_user,
                password=settings.neo4j_password,
                llm_client=llm_client,
                embedder=embedder,
                cross_encoder=cross_encoder,
            )

            # 首次初始化：创建索引和约束
            await graphiti.build_indices_and_constraints()

            _graphiti_instance = graphiti
            logger.info("Graphiti 初始化成功，连接 %s", settings.neo4j_uri)
            return graphiti
        except Exception:
            # 若 Graphiti 已创建但后续步骤失败，关闭连接池避免泄漏
            if graphiti is not None:
                try:
                    await graphiti.close()
                except Exception as close_err:
                    logger.warning("关闭失败的 Graphiti 连接时出错: %s", close_err)
            logger.exception("Graphiti 初始化失败（Neo4j 可能未启动）")
            return None


async def close_graphiti():
    """关闭 Graphiti 连接。"""
    global _graphiti_instance
    async with _graphiti_init_lock:
        if _graphiti_instance is not None:
            await _graphiti_instance.close()
            _graphiti_instance = None
        # 重置 reranker 状态，避免下次 init 前读到陈旧值
        set_cross_encoder_available(False)
