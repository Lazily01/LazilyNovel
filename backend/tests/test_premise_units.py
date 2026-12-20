"""Source age and elapsed-time quantities cannot substitute for each other."""
from src.extraction.semantic_review import _premise_units_match


def test_age_cannot_certify_years_ago():
    assert not _premise_units_match("妹妹十三年前溺亡", "妹妹十三岁溺亡，二十二年前发生。")


def test_correct_years_ago_can_be_spelled_with_digits():
    assert _premise_units_match("妹妹22年前溺亡", "妹妹十三岁溺亡，二十二年前发生。")


def test_age_and_elapsed_duration_are_both_kept_distinct():
    assert _premise_units_match("妹妹13岁去世，22年前发生", "妹妹十三岁去世，二十二年前发生。")


def test_quantity_in_question_is_not_certified_as_a_factual_number():
    assert _premise_units_match("她离开了多少年？", "她离开多年了。")


def test_elapsed_time_cannot_certify_age():
    assert not _premise_units_match("他20岁去世", "他20年前去世。")


def test_same_numeric_amount_in_wrong_unit_is_not_support():
    assert not _premise_units_match("已经付30万元", "合同提到30天，现金只付3万元。")
