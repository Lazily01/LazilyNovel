import hashlib
import pytest
from app.services.memory_time import is_time_expression
from app.services.writing_context import chapter_scene_settings
from src.models.chapter_fact import ChapterFact


@pytest.mark.parametrize("value", ["生日的第二天", "天还没有亮", "翻案后的第三天", "夜里十一点", "白天", "快中午", "14:37", "03：17", "康熙三年", "许玉兰他们走后的下午", "两小时后", "三个月后", "半炷香后", "一盏茶后"])
def test_calendar_clock_and_relative_narrative_times_remain_representable(value):
    assert is_time_expression(value)


@pytest.mark.parametrize("value", ["那时候天快黑了", "一直说到天完全黑下来", "天色渐渐亮了", "天蒙蒙亮", "天大亮"])
def test_light_phase_is_a_real_time_expression_without_promoting_action(value):
    assert is_time_expression(value)


@pytest.mark.parametrize("value", ["许三观把三乐叫到面前", "许三观又去找李血头", "他掏出手机", "看见两个人", "划了五刀", "花了三块钱", ""])
def test_plain_actions_are_not_a_time_dimension(value):
    assert not is_time_expression(value)


def test_even_a_verbatim_action_does_not_fill_time_but_other_scene_fields_survive():
    body = "许三观又去找李血头。"
    fact = ChapterFact(novel_id="qa", chapter_id=3, source_digest=hashlib.sha256(body.encode()).hexdigest(),
        scene_contexts=[{"narrative_frame": "current", "time": "许三观又去找李血头", "time_evidence": body,
                         "location": "医院", "location_evidence": body}])
    scenes = chapter_scene_settings(body, fact)
    assert scenes[0]["time"] == "" and scenes[0]["time_evidence"] == ""
    assert scenes[0]["location"] == "医院"
