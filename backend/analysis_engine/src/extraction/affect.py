"""Merge sourced chapter observations without discarding partial new data."""
from __future__ import annotations

# Stable Chinese labels for automatic observations. Free-form model text had
# put bodily sensations and actions into emotion badges. Author profile tags
# remain unrestricted and separate from this extraction vocabulary.
EMOTION_LABELS = frozenset("平静 紧张 不安 担忧 恐惧 恐慌 害怕 愤怒 恼怒 恼火 悲伤 难过 喜悦 高兴 兴奋 愉悦 惊讶 震惊 疑惑 困惑 羞愧 害羞 内疚 愧疚 失望 绝望 焦虑 焦躁 焦急 烦躁 轻松 放松 释然 安心 惆怅 委屈 尴尬 纠结 怀念 期待 好奇 厌恶 嫉妒 怜悯 自豪 满足 无奈 警惕 警觉 戒备 沉重 低落".split())
ATTITUDE_LABELS = frozenset("关心 友善 善意 亲近 亲热 冷淡 冷漠 疏离 疏远 敌意 敌对 怀疑 戒备 警惕 警觉 信任 信赖 不信任 尊重 敬重 恭敬 轻视 鄙视 排斥 厌恶 反感 欣赏 认可 喜欢 爱慕 感激 感恩 愧疚 内疚 依赖 顺从 不满 担忧 害怕 恐惧 同情 怜悯 支持 愤怒 讨好".split())


def observation_start(body: str, observation) -> int | None:
    quote = observation.evidence.strip()
    start = observation.source_start
    if type(start) is int and start >= 0 and body[start:start + len(quote)] == quote:
        return start
    from src.extraction.chapter_fact_extractor.source_evidence import source_start
    return source_start(body, quote)


def order_observations(body: str, observations) -> bool:
    """Sort only when every quote has a verified position; return completeness."""
    starts = [observation_start(body, observation) for observation in observations]
    for observation, start in zip(observations, starts):
        observation.source_start = start
    if any(start is None for start in starts):
        return False
    observations.sort(key=lambda observation: observation.source_start)
    return True


def merge_observations(first, second) -> dict:
    result = {"affect_review_needed": first.affect_review_needed or second.affect_review_needed}
    for field in ("emotions", "attitudes"):
        left, right = getattr(first, field), getattr(second, field)
        result[field] = None if left is None and right is None else [*(left or []), *(right or [])]
        if (left is None) != (right is None):
            result["affect_review_needed"] = True
    return result
