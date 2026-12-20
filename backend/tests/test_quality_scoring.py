"""质量评分接口的确定性部分：不调模型，锁住口径与文风家族比对。"""
from __future__ import annotations

from app.services.quality_scoring import score_text

HUMAN_LIKE = """“你迟到了。”老崔说。
“路上堵。”周野把工牌塞进口袋。
“堵了四十分钟？”
“嗯。”
老崔没再问，把排班表推过来。
周野低头看，自己的名字被划掉了。
“谁划的？”
“你自己看。”
"""

AI_LIKE = (
    "夜色像一块浸了水的黑布，缓缓地压在城市的头顶，路灯的光晕在雨雾里散开，"
    "像无数根细针扎进他早已麻木的神经里。周野站在安检机旁边，指节泛白，喉结滚动，"
    "胸口发紧，后颈一阵阵发凉。他想起很多年前的那个雨夜，雨水顺着屋檐落下来，"
    "像一场没有尽头的告别，他的心里忽然涌起一种说不清道不明的酸涩，仿佛有什么东西"
    "正在从他的身体里一点点抽离。他深吸一口气，缓缓地抬起头，目光穿过玻璃门，"
    "落在空荡荡的站厅里，那里没有一个人，只有风从出口灌进来，吹动墙上的告示。"
)


def test_human_like_text_scores_higher_than_ai_like() -> None:
    human = score_text(HUMAN_LIKE, style_pack_id="suspense-mystery")
    ai = score_text(AI_LIKE, style_pack_id="suspense-mystery")

    assert human["voice_family"] == "cold-restraint"
    assert human["passed"] > ai["passed"]
    assert human["style_score"] > ai["style_score"]
    assert human["word_count"] > 0
    assert len(human["checks"]) >= 5


def test_ai_like_text_fails_paragraph_and_simile_checks() -> None:
    ai = score_text(AI_LIKE, style_pack_id="suspense-mystery")
    failed = {item["key"] for item in ai["checks"] if not item["pass"]}

    assert "dialogue_pct" in failed
    assert "paragraph_median" in failed
    assert "simile_per_1000" in failed


def test_checks_are_reproducible_and_include_targets() -> None:
    first = score_text(HUMAN_LIKE, style_pack_id="suspense-mystery")
    second = score_text(HUMAN_LIKE, style_pack_id="suspense-mystery")

    assert first == second
    for item in first["checks"]:
        assert {"key", "label", "value", "target", "pass"} <= set(item)
