"""文风粗分（仅用于候选对比/仪表盘，不再触发自动重写）。"""
from app.services.chapter_quality import style_quality_score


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
