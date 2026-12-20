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

    # 段落：按**任意换行**切分。
    # 修 bug（2026-09-19）：原来按空行（\n\s*\n）切，而 html_to_text 段落之间只给单换行
    # （`</p>` → "\n"），于是整章被算成 1 段，para_len_avg 实际等于「章节长度」
    # （实测书 69 报 2401 字/段，真实段落是几十字）。
    paras = [p.strip() for p in re.split(r"\n+", stripped) if p.strip()]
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


# ─── 基准与漂移距离（2026-09-19 追加）────────────────────────────
# 已有能力：compute_fingerprint（11 维）+ extract_style_profile（样章 → 配方 + 指纹）。
# 缺的是「一本书的基准从哪来」和「一个统一口径的距离」——本段补这两件。
#
# 为什么要「距离」而不是各维度分别设阈值：原先 check_appeal 只比 2 维
# （平均句长 >30%、对话占比 >0.3），口径是拍的、且只打印警告不影响行为。
# 统一成一个 0~1 的数以后，写/修订/验收可以用同一把尺子。

# 权重按「读者可感知程度」定：对话密度与句长节奏最先被察觉，标点习惯再次。
_DIST_WEIGHTS: dict[str, float] = {
    "dialogue_ratio": 1.6,
    "avg_sentence_len": 1.4,
    "short_sentence_ratio": 1.2,
    "long_sentence_ratio": 0.8,
    "sentence_len_std": 0.8,
    "para_len_avg": 0.6,
    "comma_density": 0.5,
    "exclam_density": 0.4,
    "question_density": 0.3,
    "han_ttr": 0.4,
}
# 实测口径（自家书，见 docs/reviews/zcode-changes-2026-09-19.md §12）：
# <0.10 基本一致 / 0.10~0.20 轻微 / 0.20~0.35 可察觉 / >0.35 明显漂移
DRIFT_NOTICEABLE = 0.20
DRIFT_SEVERE = 0.35


def _rel_diff(a: float, b: float) -> float:
    """有界对称的相对差异（0=一致）。"""
    return abs(a - b) / (abs(a) + abs(b) + 1e-6)


def fingerprint_distance(base: dict[str, Any], other: dict[str, Any]) -> float | None:
    """两个指纹的加权距离（0~1，越大越不像）。任一指纹不可用时返回 None。"""
    if not base or not other:
        return None
    if float(base.get("char_count") or 0) < 200 or float(other.get("char_count") or 0) < 200:
        return None
    total_w = 0.0
    acc = 0.0
    for key, w in _DIST_WEIGHTS.items():
        if key not in base or key not in other:
            continue
        acc += w * _rel_diff(float(base[key]), float(other[key]))
        total_w += w
    if total_w == 0:
        return None
    return round(acc / total_w, 4)


def drift_label(distance: float | None) -> str:
    if distance is None:
        return "无法比较（文本过短或缺少基准）"
    if distance < 0.10:
        return "与基准基本一致"
    if distance < DRIFT_NOTICEABLE:
        return "轻微偏离"
    if distance < DRIFT_SEVERE:
        return "可察觉的漂移"
    return "明显漂移"


def build_baseline_from_chapters(texts: list[str]) -> dict[str, Any]:
    """从多章正文汇总出「本书文风基准」。

    做法是**拼接后统一统计**（而不是各章指纹求平均）：句长分布/标点密度这类
    比值指标对拼接是稳健的，而逐章平均会让短章与长章等权、引入偏差。
    """
    joined = "\n\n".join(t for t in texts if t and t.strip())
    return compute_fingerprint(joined)


def baseline_text(fp: dict[str, Any]) -> str:
    """把基准指纹转成可注入提示词的一段话（写作与修订共用同一份标准）。"""
    if not fp or float(fp.get("char_count") or 0) < 200:
        return ""
    return (
        "【本书文风基准（由该书已有章节统计得出，请贴近它）】\n"
        f"- 平均句长约 {fp.get('avg_sentence_len')} 字；短句（≤10字）占 "
        f"{float(fp.get('short_sentence_ratio') or 0) * 100:.0f}%，长句（>30字）占 "
        f"{float(fp.get('long_sentence_ratio') or 0) * 100:.0f}%\n"
        f"- 对话占比约 {float(fp.get('dialogue_ratio') or 0) * 100:.0f}%（引号内文字占全文比例）\n"
        f"- 标点习惯（每百字）：逗号 {fp.get('comma_density')} · 感叹 {fp.get('exclam_density')} · "
        f"问号 {fp.get('question_density')}\n"
        f"- 平均段落 {fp.get('para_len_avg')} 字\n"
        "贴法：句长节奏、对话密度与标点习惯向它靠；"
        "**不要**为了「更规范/更有文采」把短句统一拉长、把口语改书面语、把对话改叙述。"
    )
