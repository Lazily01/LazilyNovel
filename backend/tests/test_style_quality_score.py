"""文风候选评分与重写触发。"""
from app.services.chapter_quality import needs_style_retry, style_quality_score


def test_style_score_rewards_human_style_and_penalizes_ai_style():
    human = {
        "dialogue_pct": 33.6,
        "avg_sentence": 9.56,
        "avg_paragraph": 16.5,
        "body_feeling": 1,
        "template_phrase": 0,
        "flavor_per_500": 0,
    }
    ai = {
        "dialogue_pct": 7.0,
        "avg_sentence": 18.35,
        "avg_paragraph": 57.0,
        "body_feeling": 5,
        "template_phrase": 2,
        "flavor_per_500": 2.0,
    }
    assert style_quality_score(human) > style_quality_score(ai)
    assert style_quality_score(human) >= 8


def test_style_retry_triggered_by_dialogue_paragraph_or_body_flags():
    assert needs_style_retry({"dialogue_pct": 13.6, "avg_paragraph": 30, "body_feeling": 0})
    assert needs_style_retry({"dialogue_pct": 30, "avg_paragraph": 47.1, "body_feeling": 0})
    assert needs_style_retry({"dialogue_pct": 30, "avg_paragraph": 20, "body_feeling": 11})
    assert not needs_style_retry({"dialogue_pct": 30, "avg_paragraph": 20, "body_feeling": 1})
