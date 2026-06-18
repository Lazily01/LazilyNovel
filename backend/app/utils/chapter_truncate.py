"""章节内容截断工具。

提供统一的"自适应截断"策略，替代各处分散的硬编码限制。

借鉴 MiroFish 的分级预算设计：
- 不同分析类型有不同的上下文限制
- 由 settings 统一管理参数，不再散布魔法数字
"""

from __future__ import annotations

# ─── 分级预算（参考 MiroFish SimulationConfigGenerator） ──────
# 图谱构建（Graphiti add_episode，每章走一次 LLM 提取）
MAX_TOTAL_CHARS_GRAPH = 200_000       # 100K tokens
# 走向预测（ReACT，多轮检索，上下文预算较大）
MAX_TOTAL_CHARS_PREDICTION = 160_000  # 80K tokens
# 角色推演（simulate_characters，专注角色互动）
MAX_TOTAL_CHARS_SIMULATION = 100_000  # 50K tokens
# 时间线 / 脑图（analysis_service，单次 LLM 调用）
MAX_TOTAL_CHARS_ANALYSIS = 120_000    # 60K tokens
# 本体生成（ontology，只需前几章）
MAX_TOTAL_CHARS_ONTOLOGY = 30_000     # 15K tokens

# 单章上限
MAX_PER_CHAPTER_GRAPH = 4_000
MAX_PER_CHAPTER_ANALYSIS = 3_000
MAX_PER_CHAPTER_DEFAULT = 2_000


def smart_truncate(
    chapters: list[dict],
    *,
    max_total: int = MAX_TOTAL_CHARS_GRAPH,
    max_per_chapter: int = MAX_PER_CHAPTER_DEFAULT,
) -> list[dict]:
    """自适应截断章节内容。

    策略：
    1. 先对每章截断到 max_per_chapter
    2. 从头累加直到超过 max_total
    3. 如果章节总数不超过 max_total/max_per_chapter，全部保留
    4. 如果超过，采用"头+尾"策略：前60% +后40%

    返回截断后的章节列表（保持原顺序）。
    """
    if not chapters:
        return chapters

    # 每章先截断到单章上限
    truncated: list[dict] = []
    for ch in chapters:
        content = ch.get("content", "")
        if not content:
            continue
        ch_copy = dict(ch)
        ch_copy["content"] = content[:max_per_chapter]
        truncated.append(ch_copy)

    if not truncated:
        return truncated

    # 计算总字符数
    total = sum(len(ch["content"]) for ch in truncated)
    if total <= max_total:
        return truncated

    # 超过预算：头+尾策略。
    # 关键：限制章节数量，而非压缩单章内容。每章给足上下文才能提取到有意义的关系。
    max_chapters = max_total // max_per_chapter  # 200000 / 4000 = 50章
    head_take = int(max_chapters * 0.6)
    tail_take = max_chapters - head_take

    result: list[dict] = []
    # 头部：前 N 章，保持完整内容
    for ch in truncated[:head_take]:
        result.append(ch)
    # 尾部：最后 N 章，保持完整内容
    for ch in truncated[-tail_take:]:
        if ch not in result:
            result.append(ch)
    return result


def smart_truncate_analysis(chapters: list[dict]) -> list[dict]:
    """时间线/脑图专用截断（较小预算）。"""
    return smart_truncate(
        chapters,
        max_total=MAX_TOTAL_CHARS_ANALYSIS,
        max_per_chapter=MAX_PER_CHAPTER_ANALYSIS,
    )


def smart_truncate_graph(chapters: list[dict]) -> list[dict]:
    """图谱构建专用截断（最大预算）。"""
    return smart_truncate(
        chapters,
        max_total=MAX_TOTAL_CHARS_GRAPH,
        max_per_chapter=MAX_PER_CHAPTER_GRAPH,
    )


def smart_truncate_prediction(chapters: list[dict]) -> list[dict]:
    """走向预测专用截断。"""
    return smart_truncate(
        chapters,
        max_total=MAX_TOTAL_CHARS_PREDICTION,
        max_per_chapter=MAX_PER_CHAPTER_DEFAULT,
    )


def smart_truncate_simulation(chapters: list[dict]) -> list[dict]:
    """角色推演专用截断。"""
    return smart_truncate(
        chapters,
        max_total=MAX_TOTAL_CHARS_SIMULATION,
        max_per_chapter=MAX_PER_CHAPTER_DEFAULT,
    )


def smart_truncate_ontology(chapters: list[dict]) -> list[dict]:
    """本体生成专用截断（最小预算）。"""
    return smart_truncate(
        chapters,
        max_total=MAX_TOTAL_CHARS_ONTOLOGY,
        max_per_chapter=MAX_PER_CHAPTER_DEFAULT,
    )
