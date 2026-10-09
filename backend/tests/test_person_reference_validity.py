"""Proper names and scoped kinship survive; crowds and prose remain filtered."""
import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()
from src.extraction.fact_validator import _is_generic_person


@pytest.mark.parametrize("name", [
    "莱奥塔尔夫人", "王夫人", "赵先生", "戴丽莎夫人", "迈克尔先生",
    "阿列克桑德拉·米哈伊洛夫娜", "阿列克谢·尼基福雷奇", "让-雅克·卢梭",
    "Charles Dickens", "Иван Сергеевич Тургенев",
])
def test_explicit_name_structure_is_not_rejected_by_chinese_short_name_heuristics(name):
    assert _is_generic_person(name) is None


@pytest.mark.parametrize("name", [
    "一位夫人", "那位夫人", "老妇人", "年轻的夫人", "漂亮夫人", "村长的妻子",
    "穿着一件很旧衣裙的妇人", "一个高大英俊的男人", "一群小妖", "数十个青年",
    "飞东洋游普世感恩行孝黄毛红嘴白鹦哥",
])
def test_vague_collectives_and_descriptions_are_still_filtered(name):
    assert _is_generic_person(name) is not None


def test_kinship_reference_requires_an_identified_person_in_this_chapter():
    assert _is_generic_person("阿青的母亲", known_names={"阿青"}) is None
    assert _is_generic_person("小海的娘", known_names={"小海"}) is None
    assert _is_generic_person("阿青的四叔", known_names={"阿青"}) is None
    assert _is_generic_person("小海的祖母", known_names={"小海"}) is None
    assert _is_generic_person("宁安的二哥", known_names={"宁安"}) is None
    assert _is_generic_person("阿青的母亲") is not None
    assert _is_generic_person("阿青的母亲", known_names={"别的章节人物"}) is not None
    assert _is_generic_person("一个男人的母亲", known_names={"一个男人"}) is not None
    assert _is_generic_person("穿着红衣的阿青", known_names={"阿青"}) is not None
    assert _is_generic_person("宁安的二哥") is not None
    assert _is_generic_person("宁安的四十个哥哥", known_names={"宁安"}) is not None
