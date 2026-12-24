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


# ─── 样章校准基线 + 零频套话黑名单 + 人味/漂移量化 ──────────────
# 吸收 webnovel-craft（--calibrate 基线防跨章漂移）、novel-refpack（零频黑名单）、
# renwei（量化评分对比改前后效果），全流程零 LLM。
_AI_CLICHE_TERMS: tuple[str, ...] = (
    "空气凝固",
    "眼神一冷",
    "嘴角勾起",
    "指节发白",
    "瞳孔一缩",
    "喉咙发紧",
    "深吸一口气",
    "眼底",
    "一抹",
    "不由得",
    "心中一凛",
    "声音沙哑",
    "仿佛时间静止",
)


def _count_similes(text: str) -> int:
    from app.services.prose_hygiene_lint import _extract_similes

    return len(_extract_similes(text or ""))


def compute_style_calibration(text: str) -> dict[str, Any]:
    """从样章或已写正文算出零 LLM 校准基线与零频套话避用清单。"""
    raw = (text or "").strip()
    fp = compute_fingerprint(raw)
    char_count = int(fp.get("char_count") or 0)
    per_k_base = max(char_count, 1) / 1000.0
    sim_count = _count_similes(raw)
    simile_per_1000 = round(sim_count / per_k_base, 2) if char_count else 0.0
    ellipsis_per_1000 = round(len(re.findall(r"…+|\.{3,}", raw)) / per_k_base, 2) if char_count else 0.0
    emdash_per_1000 = round(len(re.findall(r"——+", raw)) / per_k_base, 2) if char_count else 0.0

    # 仅在样章长度 ≥ 50 字时提取零频套话清单（最多 8 个），防止极短片段误判。
    avoid_terms: list[str] = []
    if char_count >= 50:
        avoid_terms = [term for term in _AI_CLICHE_TERMS if term not in raw][:8]

    return {
        "fingerprint": fp,
        "char_count": char_count,
        "avg_sentence_len": fp["avg_sentence_len"],
        "para_len_avg": fp["para_len_avg"],
        "dialogue_ratio": fp["dialogue_ratio"],
        "simile_per_1000": simile_per_1000,
        "ellipsis_per_1000": ellipsis_per_1000,
        "emdash_per_1000": emdash_per_1000,
        "avoid_terms": avoid_terms,
        "preserves_figurative": bool(simile_per_1000 >= 2.5 and char_count >= 120),
    }


def calibration_anchor_text(cal: dict[str, Any] | None) -> str:
    """将样章校准基线转成自然语言写前提示（不含会被 _strip_quota_lines 剔除的键名）。"""
    if not isinstance(cal, dict) or int(cal.get("char_count") or 0) < 50:
        return ""
    dlg_pct = round(float(cal.get("dialogue_ratio") or 0) * 100)
    lines = [
        f"实测基线参考：段均约 {cal.get('para_len_avg')} 字、平均句长约 {cal.get('avg_sentence_len')} 字、"
        f"对话占比约 {dlg_pct}%、比喻密度约 {cal.get('simile_per_1000')}/千字（贴近这个呼吸，勿滑向统一腔调）。"
    ]
    avoid = [str(x).strip() for x in (cal.get("avoid_terms") or []) if str(x).strip()][:8]
    if avoid:
        lines.append("样章未出现的常见套话（本章尽量避用）：" + "、".join(avoid) + "。")
    return "\n".join(lines)


def _paragraph_len_median(text: str) -> float:
    paras = [len(re.sub(r"\s+", "", p)) for p in re.split(r"\n+", (text or "").strip()) if p.strip()]
    if not paras:
        return 0.0
    paras.sort()
    mid = len(paras) // 2
    if len(paras) % 2 == 1:
        return float(paras[mid])
    return round((paras[mid - 1] + paras[mid]) / 2.0, 1)


def _avg_clause_len(text: str) -> float:
    parts = [p.strip() for p in re.split(r"[，,、。！？；!?;…：:]+", (text or "").strip()) if p.strip()]
    return round(sum(len(p) for p in parts) / len(parts), 2) if parts else 0.0


def _range_drift(
    cur_fp: dict[str, Any],
    cur_sim_per_k: float,
    family_vector: dict[str, Any],
    *,
    cur_para_median: float | None = None,
    cur_clause_len: float | None = None,
) -> dict[str, Any]:
    checks: list[tuple[str, float, list[float], str]] = []
    # family_vector 的 paragraph_len_median 是中位数，avg_sentence_len 是分句级短句口径（8~19 字），
    # 不能直接拿整句长度或段落均值硬比，否则正常中文好稿也会被误判越界。
    sent_bounds = family_vector.get("avg_sentence_len")
    use_clause = (
        cur_clause_len is not None
        and isinstance(sent_bounds, (list, tuple))
        and len(sent_bounds) == 2
        and float(sent_bounds[1]) <= 22
    )
    sent_val = float(cur_clause_len) if use_clause else float(cur_fp.get("avg_sentence_len") or 0)
    sent_label = "分句均长" if use_clause else "平均句长"
    para_val = float(cur_para_median) if cur_para_median is not None else float(cur_fp.get("para_len_avg") or 0)
    para_label = "段长中位" if cur_para_median is not None else "段均字数"
    pairs = (
        ("dialogue_ratio", float(cur_fp.get("dialogue_ratio") or 0), family_vector.get("dialogue_ratio"), "对话占比"),
        ("avg_sentence_len", sent_val, sent_bounds, sent_label),
        ("para_len_avg", para_val, family_vector.get("paragraph_len_median"), para_label),
        ("simile_per_1000", cur_sim_per_k, family_vector.get("simile_per_1000"), "比喻/千字"),
    )
    outside = 0
    deltas: dict[str, dict[str, Any]] = {}
    for key, val, bounds, label in pairs:
        if not (isinstance(bounds, (list, tuple)) and len(bounds) == 2):
            continue
        lo, hi = float(bounds[0]), float(bounds[1])
        status = "ok"
        if val < lo:
            status = "low"
            outside += 1
        elif val > hi:
            status = "high"
            outside += 1
        deltas[key] = {"label": label, "value": round(val, 2), "range": [lo, hi], "status": status}
        checks.append((key, val, [lo, hi], status))
    if not checks:
        return {"source": "none", "distance": None, "label": "暂无可用声线基线", "deltas": {}}
    ratio = outside / len(checks)
    if outside == 0:
        label = "符合声线家族区间"
    elif ratio <= 0.5:
        label = f"轻微偏离（{outside}/{len(checks)} 项越界）"
    else:
        label = f"明显偏离（{outside}/{len(checks)} 项越界）"
    return {"source": "voice_family", "distance": round(ratio, 2), "label": label, "deltas": deltas}


def score_voice_and_drift(
    body: str,
    *,
    baseline: dict[str, Any] | None = None,
    avoid_terms: list[str] | None = None,
    family_vector: dict[str, Any] | None = None,
    prev_texts: list[str] | None = None,
    canon_names: list[str] | None = None,
    preserves_figurative: bool = False,
) -> dict[str, Any]:
    """零 LLM 计算「人味/去套话分（0–100）」与「相对于样章/家族基线的漂移报告」。"""
    from app.services.prose_hygiene_lint import scan_prose_slop

    text = (body or "").strip()
    if not text:
        return {
            "ai_voice_score": 0,
            "current": {},
            "drift": {"source": "none", "distance": None, "label": "正文为空", "deltas": {}},
            "avoid_term_hits": [],
        }

    cur_fp = compute_fingerprint(text)
    char_count = int(cur_fp.get("char_count") or 0)
    per_k_base = max(char_count, 1) / 1000.0
    sim_count = _count_similes(text)
    cur_sim_per_k = round(sim_count / per_k_base, 2)

    cleaned_avoid = [str(x).strip() for x in (avoid_terms or []) if str(x).strip()]
    slop = scan_prose_slop(text, prev_texts=prev_texts, names=canon_names, avoid_terms=cleaned_avoid)
    findings = slop.get("findings") or []

    avoid_term_hits = [
        {"term": t, "count": text.count(t)}
        for t in cleaned_avoid
        if t in text
    ]

    # 基线优先级：作者样章/已写章 fingerprint > 声音家族区间
    base_fp: dict[str, Any] | None = None
    base_sim: float | None = None
    if isinstance(baseline, dict) and baseline:
        if isinstance(baseline.get("fingerprint"), dict):
            base_fp = baseline["fingerprint"]
            if baseline.get("simile_per_1000") is not None:
                base_sim = float(baseline["simile_per_1000"])
        elif baseline.get("char_count"):
            base_fp = baseline

    if base_fp and float(base_fp.get("char_count") or 0) >= 200 and char_count >= 200:
        dist = fingerprint_distance(base_fp, cur_fp)
        deltas: dict[str, dict[str, Any]] = {
            "para_len_avg": {
                "label": "段均字数",
                "value": cur_fp["para_len_avg"],
                "baseline": base_fp.get("para_len_avg"),
                "delta": round(float(cur_fp["para_len_avg"]) - float(base_fp.get("para_len_avg") or 0), 1),
            },
            "dialogue_ratio": {
                "label": "对话占比",
                "value": cur_fp["dialogue_ratio"],
                "baseline": base_fp.get("dialogue_ratio"),
                "delta": round(float(cur_fp["dialogue_ratio"]) - float(base_fp.get("dialogue_ratio") or 0), 3),
            },
            "avg_sentence_len": {
                "label": "平均句长",
                "value": cur_fp["avg_sentence_len"],
                "baseline": base_fp.get("avg_sentence_len"),
                "delta": round(float(cur_fp["avg_sentence_len"]) - float(base_fp.get("avg_sentence_len") or 0), 1),
            },
        }
        if base_sim is not None:
            deltas["simile_per_1000"] = {
                "label": "比喻/千字",
                "value": cur_sim_per_k,
                "baseline": base_sim,
                "delta": round(cur_sim_per_k - base_sim, 2),
            }
        drift = {"source": "sample_baseline", "distance": dist, "label": drift_label(dist), "deltas": deltas}
    elif isinstance(family_vector, dict) and family_vector:
        drift = _range_drift(
            cur_fp,
            cur_sim_per_k,
            family_vector,
            cur_para_median=_paragraph_len_median(text),
            cur_clause_len=_avg_clause_len(text),
        )
    else:
        drift = {"source": "none", "distance": None, "label": "暂无基准（贴样章或写满3章自动校准）", "deltas": {}}

    # 人味分（满分 100，越高越干净自然；文学/古言声线放宽正常比喻阈值）
    score = 100
    score -= min(20, sum(5 for f in findings if f.get("category") == "tic_repeat"))
    score -= min(18, sum(6 for f in findings if f.get("category") == "neg_parallel"))
    score -= min(21, sum(7 for f in findings if f.get("category") == "repeat_simile"))
    if any(f.get("category") == "closing_echo" for f in findings):
        score -= 8
    score -= min(15, 3 * len(avoid_term_hits))
    allowed_sim = (
        max(3.8, (base_sim or 2.5) * 1.5)
        if preserves_figurative
        else (max(2.5, base_sim * 1.4) if base_sim is not None else 2.5)
    )
    if cur_sim_per_k > allowed_sim:
        score -= min(20, int((cur_sim_per_k - allowed_sim) * 4))

    return {
        "ai_voice_score": max(0, min(100, score)),
        "current": {
            "char_count": char_count,
            "avg_sentence_len": cur_fp["avg_sentence_len"],
            "para_len_avg": cur_fp["para_len_avg"],
            "dialogue_ratio": cur_fp["dialogue_ratio"],
            "simile_per_1000": cur_sim_per_k,
            "simile_count": sim_count,
        },
        "drift": drift,
        "avoid_term_hits": avoid_term_hits,
    }
