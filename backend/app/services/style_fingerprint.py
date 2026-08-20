"""文风指纹服务 — 中文统计指纹（纯代码，无 LLM 成本）+ 样章文风配方提取。

三层文风体系中的两层：
1. 统计指纹（compute_fingerprint）：对任意文本算同一套数值指标，供
   写后漂移检测对比（由写作核心在爽感验收时调用）。
2. 样章文风配方（extract_style_profile）：LLM 定性配方（复用 style_service
   的 7 维提取）+ 统计指纹，一并存进 story.style_constraint 的
   style_profile 字段，写章时注入。

style_constraint 最终 schema（与写作核心的接口约定）：
{
  "tone": "...",             # 原有字段保留
  "style_profile": {
    "recipe": "自然语文风配方（注入写章 prompt）",
    "fingerprint": { ...统计指纹... }
  }
}
"""
from __future__ import annotations

import re
from typing import Any

from app.core.logging import get_logger
from app.services.style_service import extract_style_constraint, format_style_for_prompt
from app.services.text_model import TextModelConfig

logger = get_logger("services.style_fingerprint")

# 句末切分：中文句号/问号/叹号/分号/省略号（连续省略号算一个句末）
_SENTENCE_SPLIT = re.compile(r"[。！？；!?;…]+")
# 中文标点（统计用）
_COMMA_RE = re.compile(r"[，,、]")
_EXCLAM_RE = re.compile(r"[！!]")
_QUESTION_RE = re.compile(r"[？?]")
# 引号内文本（对话占比）
_QUOTE_RE = re.compile(r"[“”\"「」『』]([^“”\"「」『』]*)[“”\"「」『』]")
# 汉字
_HAN_RE = re.compile(r"[\u4e00-\u9fff]")


def _sentence_lengths(text: str) -> list[int]:
    parts = [p for p in _SENTENCE_SPLIT.split(text) if p.strip()]
    return [len(p.strip()) for p in parts]


def compute_fingerprint(text: str) -> dict[str, Any]:
    """对任意中文小说文本计算统计指纹（纯代码，无 LLM）。

    返回字段（全为数值，供漂移比对）：
    - char_count: 去空白总字符数
    - avg_sentence_len / sentence_len_std: 平均句长与标准差
    - short_sentence_ratio / long_sentence_ratio: 短句(≤10字)/长句(>30字)占比
    - comma_density / exclam_density / question_density: 每百字标点密度
    - para_len_avg: 平均段落长度（按空行分段的非空段）
    - dialogue_ratio: 引号内字符占比
    - han_ttr: 汉字级词汇丰富度（不同汉字数/总汉字数）
    """
    stripped = text.strip()
    if not stripped:
        return {
            "char_count": 0, "avg_sentence_len": 0.0, "sentence_len_std": 0.0,
            "short_sentence_ratio": 0.0, "long_sentence_ratio": 0.0,
            "comma_density": 0.0, "exclam_density": 0.0, "question_density": 0.0,
            "para_len_avg": 0.0, "dialogue_ratio": 0.0, "han_ttr": 0.0,
        }

    # 去掉所有空白后的正文
    compact = re.sub(r"\s+", "", stripped)
    char_count = len(compact)
    base = max(char_count, 1)

    sent_lens = _sentence_lengths(stripped)
    if sent_lens:
        avg_len = sum(sent_lens) / len(sent_lens)
        variance = sum((x - avg_len) ** 2 for x in sent_lens) / len(sent_lens)
        std = variance ** 0.5
        short_ratio = sum(1 for x in sent_lens if x <= 10) / len(sent_lens)
        long_ratio = sum(1 for x in sent_lens if x > 30) / len(sent_lens)
    else:
        avg_len = std = short_ratio = long_ratio = 0.0

    # 段落（按空行切分）
    paras = [p.strip() for p in re.split(r"\n\s*\n", stripped) if p.strip()]
    para_avg = sum(len(re.sub(r"\s+", "", p)) for p in paras) / len(paras) if paras else 0.0

    # 对话占比：引号内字符
    quoted_chars = sum(len(re.sub(r"\s+", "", m)) for m in _QUOTE_RE.findall(stripped))

    # 汉字 TTR
    han_chars = _HAN_RE.findall(compact)
    han_ttr = len(set(han_chars)) / len(han_chars) if han_chars else 0.0

    return {
        "char_count": char_count,
        "avg_sentence_len": round(avg_len, 2),
        "sentence_len_std": round(std, 2),
        "short_sentence_ratio": round(short_ratio, 3),
        "long_sentence_ratio": round(long_ratio, 3),
        "comma_density": round(len(_COMMA_RE.findall(compact)) * 100 / base, 2),
        "exclam_density": round(len(_EXCLAM_RE.findall(compact)) * 100 / base, 2),
        "question_density": round(len(_QUESTION_RE.findall(compact)) * 100 / base, 2),
        "para_len_avg": round(para_avg, 1),
        "dialogue_ratio": round(quoted_chars / base, 3),
        "han_ttr": round(han_ttr, 3),
    }


async def extract_style_profile(sample_text: str, cfg: TextModelConfig) -> dict[str, Any]:
    """从样章提取文风配方（LLM 定性 + 统计指纹）。

    返回 {"recipe": 自然语言配方, "fingerprint": {...}}。
    LLM 提取失败时降级为仅统计指纹（recipe 空串）。
    """
    fingerprint = compute_fingerprint(sample_text)

    recipe = ""
    try:
        constraint = await extract_style_constraint(sample_text, cfg)
        recipe = format_style_for_prompt(constraint)
    except Exception as exc:
        logger.warning("样章文风配方提取失败（降级为仅指纹）: %s", exc)

    return {"recipe": recipe, "fingerprint": fingerprint}
