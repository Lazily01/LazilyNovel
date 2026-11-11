"""口径一致性：基准脚本、生产门禁、评分接口必须用同一套指标。"""
from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services import chapter_quality, quality_metrics, quality_scoring
from app.services.quality_scoring import score_text
from scripts import quality_benchmark

SAMPLE = """“你迟到了。”老崔说。

“路上堵。”周野把工牌塞进口袋。

“堵了四十分钟？”

“嗯。”

老崔没再问，把排班表推过来。周野低头看，自己的名字被划掉了。

“谁划的？”

“你自己看。”

窗外的冷风灌进来，录像里的灰衣人还坐在第三排。
"""


def test_benchmark_uses_the_same_analyze_text() -> None:
    assert quality_benchmark.analyze_text is quality_metrics.analyze_text


def test_inspect_text_is_a_thin_adapter() -> None:
    assert chapter_quality.inspect_text(SAMPLE) == quality_metrics.analyze_text(SAMPLE)


def test_score_text_metrics_match_the_single_source() -> None:
    scored = score_text(SAMPLE, style_pack_id="suspense-mystery")
    expected = quality_metrics.analyze_text(SAMPLE)
    assert scored["metrics"] == expected
    assert scored["word_count"] == expected["char_count"]


def test_style_score_has_one_definition() -> None:
    assert chapter_quality.style_quality_score is quality_scoring.style_quality_score
    assert chapter_quality.needs_style_retry is quality_scoring.needs_style_retry


def test_legacy_and_canonical_keys_are_both_present() -> None:
    metrics = quality_metrics.analyze_text(SAMPLE)
    for key in ("char_count", "dialogue_ratio", "avg_sentence_len", "paragraph_len_median"):
        assert key in metrics
    for key in ("word_count", "dialogue_pct", "avg_sentence", "avg_paragraph", "body_feeling"):
        assert key in metrics
    assert metrics["dialogue_pct"] == round(metrics["dialogue_ratio"] * 100, 1)


def test_benchmark_version_reflects_the_unified_ruler() -> None:
    assert quality_benchmark.TOOL_VERSION == "1.1.0"
