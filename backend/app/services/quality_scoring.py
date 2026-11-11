"""章节质量评分：确定性体征 + 可选七维盲评。

确定性部分不调模型：指标全部来自 `quality_metrics.analyze_text`，
再与所选声音家族比对；LLM 部分只在显式 with_llm 时调用，
用于主观的「读起来像不像人」评分，不参与自动返修决策。
"""
from __future__ import annotations

import json
from typing import Any

from app.services.chapter_text import html_to_text
from app.services.quality_metrics import analyze_text
from app.services.style_families import family_for_pack

# 未指定文风包时的兜底目标：取人工网文基准的中位要求。
DEFAULT_TARGETS: dict[str, tuple[float, float]] = {
    "dialogue_pct": (28.0, 38.5),
    "avg_sentence": (0.0, 15.0),
    "paragraph_median": (0.0, 30.0),
    "simile_per_1000": (0.0, 1.5),
    "body_per_1000": (0.0, 0.3),
    "short_para_ratio": (0.5, 1.0),
}

# 唯一的一套盲评维度与权重（与 HUMAN_WEB_NOVEL_STYLE_GUIDE 第 5 节一致）。
RUBRIC_WEIGHTS: dict[str, float] = {
    "opening_hook": 0.15,
    "dialogue_naturalness": 0.20,
    "character_voice": 0.15,
    "scene_specificity": 0.15,
    "chapter_end_pull": 0.15,
    "cross_chapter_consistency": 0.10,
    "human_texture": 0.10,
}

# 指标键 → voice_vector 键（以及单位换算）。两套命名不同，这里只做一次映射。
_VECTOR_KEYS: dict[str, tuple[str, float]] = {
    "dialogue_pct": ("dialogue_ratio", 100.0),
    "avg_sentence": ("avg_sentence_len", 1.0),
    "paragraph_median": ("paragraph_len_median", 1.0),
    "simile_per_1000": ("simile_per_1000", 1.0),
    "body_per_1000": ("body_reaction_per_1000", 1.0),
    "short_para_ratio": ("short_para_ratio", 1.0),
}

# 这几项只卡上限：句子更短、段落更短、比喻更少不算质量失败。
_MAX_ONLY = {"avg_sentence", "paragraph_median", "simile_per_1000", "body_per_1000"}
_MIN_ONLY = {"short_para_ratio"}

_RUBRIC_SYSTEM = """你是网文盲评编辑。只按正文打分，不参考来源、作者或生成方式。
按七维各打 0-10 的整数分：
- opening_hook 开篇钩子
- dialogue_naturalness 对话自然度
- character_voice 人物声音
- scene_specificity 场景具体度
- chapter_end_pull 章末追读
- cross_chapter_consistency 跨章一致性（单章按篇内一致性）
- human_texture 文字人味

只输出 JSON：
{"scores":{"opening_hook":8,"dialogue_naturalness":7,"character_voice":7,"scene_specificity":8,"chapter_end_pull":8,"cross_chapter_consistency":7,"human_texture":6},"one_line":"一句话总评","weakest":"最弱一维"}
"""


def _target(key: str, vector: dict[str, Any]) -> tuple[float, float]:
    vector_key, scale = _VECTOR_KEYS.get(key, (key, 1.0))
    raw = vector.get(vector_key)
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return float(raw[0]) * scale, float(raw[1]) * scale
    return DEFAULT_TARGETS[key]


def _check(key: str, label: str, value: float, target: tuple[float, float], unit: str) -> dict[str, Any]:
    lo, hi = target
    if key in _MAX_ONLY:
        passed, target_text = value <= hi, f"≤{hi:g}{unit}"
    elif key in _MIN_ONLY:
        passed, target_text = value >= lo, f"≥{lo:g}{unit}"
    else:
        passed, target_text = lo <= value <= hi, f"{lo:g}-{hi:g}{unit}"
    return {
        "key": key,
        "label": label,
        "value": value,
        "target": target_text,
        "pass": passed,
    }


def style_quality_score(metrics: dict) -> float:
    """给“人味文风”一个可比较的粗分数，供候选重写择优。

    只做方向性排序，不代替盲评：对话/段落/句长/身体反应越接近真人区间，
    分数越高；满分 10。模板词与 AI 味词作为扣分项。
    """
    dialogue = float(metrics.get("dialogue_pct") or 0)
    avg_sentence = float(metrics.get("avg_sentence") or 0)
    avg_paragraph = float(metrics.get("avg_paragraph") or 0)
    body = float(metrics.get("body_feeling") or 0)
    template = float(metrics.get("template_phrase") or 0)
    flavor = float(metrics.get("flavor_per_500") or 0)
    score = 0.0
    if 25 <= dialogue <= 50:
        score += 3.0
    elif 20 <= dialogue < 25:
        score += 1.5
    elif 15 <= dialogue < 20:
        score += 0.5
    if avg_sentence and avg_sentence <= 15:
        score += 2.0
    elif avg_sentence and avg_sentence <= 18:
        score += 1.0
    if avg_paragraph and avg_paragraph <= 30:
        score += 2.0
    elif avg_paragraph and avg_paragraph <= 40:
        score += 1.0
    if body <= 1:
        score += 1.0
    score -= min(2.0, template * 0.8 + flavor * 0.4)
    return round(max(0.0, min(10.0, score)), 2)


def needs_style_retry(metrics: dict) -> bool:
    """首稿文风明显不达标时，允许生成第二个整章候选。"""
    return (
        float(metrics.get("dialogue_pct") or 0) < 20
        or float(metrics.get("avg_paragraph") or 0) > 40
        or float(metrics.get("body_feeling") or 0) > 2
    )


def score_text(text: str, *, hero: str = "", style_pack_id: str = "") -> dict[str, Any]:
    """对一段正文做确定性体检；不调用 LLM。"""
    raw = (text or "").strip()
    # 编辑器落库的是 HTML；直接统计标签会把句长/段长算歪。
    body = html_to_text(raw) if "<" in raw and ">" in raw else raw
    metrics = analyze_text(body, hero)
    word_count = int(metrics.get("char_count") or 0)

    family = family_for_pack(style_pack_id) if style_pack_id else None
    vector = dict((family or {}).get("voice_vector") or {})
    checks = [
        _check("dialogue_pct", "对话占比", float(metrics.get("dialogue_pct") or 0), _target("dialogue_pct", vector), "%"),
        _check("avg_sentence", "平均句长", float(metrics.get("avg_sentence") or 0), _target("avg_sentence", vector), " 字"),
        _check("paragraph_median", "段落中位", float(metrics.get("paragraph_median") or 0), _target("paragraph_median", vector), " 字"),
        _check("simile_per_1000", "比喻密度", float(metrics.get("simile_per_1000") or 0), _target("simile_per_1000", vector), " 句/千字"),
        _check("body_per_1000", "身体反应", float(metrics.get("body_per_1000") or 0), _target("body_per_1000", vector), " 次/千字"),
    ]
    if "short_para_ratio" in vector:
        lo, hi = _target("short_para_ratio", vector)
        checks.append(_check("short_para_ratio", "短段占比", float(metrics.get("short_para_ratio") or 0), (lo, hi), ""))

    passed = sum(1 for item in checks if item["pass"])
    reliable = word_count >= 300
    if not reliable:
        verdict = "样本过短，指标不具代表性"
    elif passed == len(checks):
        verdict = "达到目标区间"
    elif passed >= len(checks) - 1:
        verdict = "接近目标区间"
    else:
        verdict = "明显偏离目标区间"

    return {
        "word_count": word_count,
        "reliable": reliable,
        "style_pack_id": style_pack_id,
        "voice_family": (family or {}).get("id") or "",
        "style_score": style_quality_score(metrics),
        "passed": passed,
        "total": len(checks),
        "verdict": verdict,
        "checks": checks,
        "metrics": metrics,
    }


def _parse_json(raw: str) -> dict[str, Any] | None:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


async def score_with_llm(
    text: str,
    cfg: Any,
    *,
    chapter_title: str = "",
    premise: str = "",
) -> dict[str, Any] | None:
    """七维盲评。任何失败返回 None，调用方不应把它当硬门槛。"""
    from app.services.text_model import complete_chat

    raw_text = (text or "").strip()
    body = html_to_text(raw_text) if "<" in raw_text and ">" in raw_text else raw_text
    if not body:
        return None
    user = (
        f"【章节标题】{chapter_title or '（无）'}\n"
        f"【主线 premise】{premise or '（未提供）'}\n"
        f"【正文】\n{body[:20_000]}"
    )
    try:
        raw = await complete_chat(
            [{"role": "system", "content": _RUBRIC_SYSTEM}, {"role": "user", "content": user}],
            cfg,
            timeout=120,
            max_tokens=800,
            response_format={"type": "json_object"},
        )
    except Exception:
        return None
    data = _parse_json(raw)
    if not data:
        return None
    scores: dict[str, float] = {}
    for key in RUBRIC_WEIGHTS:
        try:
            scores[key] = max(0.0, min(10.0, float((data.get("scores") or {}).get(key))))
        except (TypeError, ValueError):
            continue
    if len(scores) != len(RUBRIC_WEIGHTS):
        return None
    weighted = sum(scores[key] * weight for key, weight in RUBRIC_WEIGHTS.items())
    one_line = str(data.get("one_line") or "")[:200]
    return {
        "scores": scores,
        "weighted": round(weighted, 1),
        "one_line": one_line,
        "summary": one_line,  # 旧调用方（build_quality_rubric）读 summary
        "weakest": str(data.get("weakest") or "")[:40],
    }
