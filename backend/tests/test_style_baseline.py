"""文风基准与配对漂移：本文件锁住三个判断口径（2026-09-19）。

1. 跨章比较**不能**当硬门槛 —— 实测人工章节自身对同一基准的距离就是 0.08~0.24，
   与 AI 章节（0.10~0.23）重叠，无法区分「漂移」与「正常波动」；
2. 配对比较（同章修订前后）**可以**当门槛 —— 实测 8 组真实修订：中位 0.051 / 最大 0.168，
   故取 0.18；
3. 修订必须带上文风基准 —— 否则它只能往「更规范、更平均」改（「改多了没原来的味」的机制）。
"""
from __future__ import annotations

from app.services.style_baseline import REVISE_PAIR_DRIFT_LIMIT, paired_drift
from app.services.style_fingerprint import (
    baseline_text,
    build_baseline_from_chapters,
    compute_fingerprint,
    drift_label,
    fingerprint_distance,
)

_HUMAN = (
    "他走进屋里，看了一眼桌上那碗面。面早就凉了，汤上结着一层油。"
    "他没说话，把筷子放下。窗外有人在喊，声音很远了。"
    "「吃吧。」女人说。「不饿。」他站着没动。"
) * 12

_AI_SLOP = (
    "阳光透过落地窗洒进宽敞的客厅，空气中弥漫着淡淡的咖啡香气。"
    "他缓缓地抬起头，眼神深邃而不可置信，嘴角勾起一抹不易察觉的弧度。"
    "时间仿佛被按下了暂停键，空气中弥漫着令人窒息的压迫感。"
) * 12


def test_baseline_needs_enough_text() -> None:
    assert build_baseline_from_chapters(["太短了"])["char_count"] < 200
    fp = build_baseline_from_chapters([_HUMAN, _HUMAN, _HUMAN])
    assert fp["char_count"] > 500


def test_distance_is_bounded_and_ordered() -> None:
    base = build_baseline_from_chapters([_HUMAN, _HUMAN, _HUMAN])
    same = fingerprint_distance(base, base)
    assert same is not None and same < 0.01

    slop = compute_fingerprint(_AI_SLOP)
    far = fingerprint_distance(base, slop)
    assert far is not None
    assert far > same, "AI 腔与人类文本的距离必须大于自我比较"


def test_pair_drift_rejects_nothing_when_identical() -> None:
    assert paired_drift(_HUMAN, _HUMAN) is not None
    assert paired_drift(_HUMAN, _HUMAN) < 0.01


def test_pair_drift_grows_for_rewrite() -> None:
    d = paired_drift(_HUMAN, _AI_SLOP)
    assert d is not None and d > REVISE_PAIR_DRIFT_LIMIT


def test_short_text_is_not_comparable() -> None:
    assert fingerprint_distance({}, {}) is None
    assert fingerprint_distance(compute_fingerprint("短"), compute_fingerprint("短")) is None


def test_drift_label_thresholds() -> None:
    assert "一致" in drift_label(0.05)
    assert "轻微" in drift_label(0.15)
    assert "可察觉" in drift_label(0.25)
    assert "明显" in drift_label(0.5)
    assert "无法比较" in drift_label(None)


def test_baseline_text_mentions_actionable_numbers() -> None:
    base = build_baseline_from_chapters([_HUMAN, _HUMAN, _HUMAN])
    text = baseline_text(base)
    assert "平均句长" in text and "对话占比" in text
    assert "不要" in text  # 明确禁止「为规范而拉长句子」
