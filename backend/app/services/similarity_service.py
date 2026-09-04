"""展示级防抄袭相似度：候选文本 vs 标杆文本 余弦相似度。

复用 analysis_engine 的 embedding 能力（优先级：主应用「AI 模型设置」里激活的
embedding 端点 → 本地 Ollama bge-m3）。向量由 analysis_engine 负责取回，本模块
只做"文本→向量→余弦"的展示级评分。

降级策略（绝不阻断主任务）：
- 任一文本为空 → 返回 None；
- embedding 端点未配置 / 维度不符 / 网络错误 → 捕获异常返回 None，调用方据此
  不附加 similarity 字段。
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Optional

from app.core.logging import get_logger

logger = get_logger("services.similarity")


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """余弦相似度（数值本身，不限幅；小于 0 也如实保留语义反向）。"""
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _embed_texts_sync(texts: list[str]) -> list[list[float]]:
    """同步取嵌入向量（在线程内执行，避免阻塞事件循环）。复用 analysis_engine。"""
    from app.core.analysis_engine import ensure_analysis_engine_importable

    ensure_analysis_engine_importable()
    from src.services.embedding_service import _embed_texts

    return _embed_texts(texts)


async def score_candidates_against_benchmark(
    benchmark_text: str,
    candidate_texts: list[str],
) -> list[Optional[float]]:
    """批量计算：标杆文本 vs 每个候选文本 的余弦相似度（0~1，两位小数）。

    标杆放首位、候选依次，一次 embed 调用省端点往返。embedding 不可用 / 失败时
    整体降级为全 None（长度对齐候选数），绝不抛错阻断调用方。
    """
    n = len(candidate_texts)
    if not benchmark_text.strip() or not any(t.strip() for t in candidate_texts):
        return [None] * n

    all_texts = [benchmark_text, *candidate_texts]
    try:
        vecs = await asyncio.to_thread(_embed_texts_sync, all_texts)
    except Exception as exc:  # 端点未配 / 维度不符 / 网络错 → 优雅降级
        logger.warning("相似度打分跳过（embedding 不可用）：%s", exc)
        return [None] * n

    if not vecs or len(vecs) != len(all_texts):
        return [None] * n

    base = vecs[0]
    out: list[Optional[float]] = []
    for v in vecs[1:]:
        sim = _cosine_similarity(base, v)
        out.append(round(max(0.0, min(1.0, sim)), 2))
    return out
