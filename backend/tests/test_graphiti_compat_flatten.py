"""Graphiti 兼容层清洗逻辑测试：嵌套属性扁平化而非字符串化。

回归保护：8-09 的补丁曾把嵌套 attributes 转成 JSON 字符串，
导致角色档案/一致性检查/记忆注入读到 "{...}" 一坨——这里固化
「扁平化为 parent_child 键」的正确行为。
"""
from __future__ import annotations

from app.services.graphiti_compat import (
    _flatten_attributes,
    _flatten_attributes_result,
    _normalize_extracted_json,
)


def test_flatten_attributes_nested_dict_expands_keys():
    """嵌套 dict 展开为 parent_child 键，不转 JSON 字符串。"""
    result = _flatten_attributes(
        {"appearance": {"hair": "黑色", "age": "12岁"}, "personality": "敏感"}
    )
    assert result == {
        "appearance_hair": "黑色",
        "appearance_age": "12岁",
        "personality": "敏感",
    }


def test_flatten_attributes_primitive_list_preserved():
    """纯 primitive 列表原样保留（不转字符串）。"""
    result = _flatten_attributes({"likes": ["读书", "音乐"], "age": 12})
    assert result["likes"] == ["读书", "音乐"]
    assert result["age"] == 12


def test_flatten_attributes_result_top_level():
    """attributes 提取入口（generate_response 路径）同样扁平化。"""
    result = _flatten_attributes_result(
        {"appearance": {"hair": "黑"}, "occupation": "养女"}
    )
    assert result == {"appearance_hair": "黑", "occupation": "养女"}


def test_flatten_attributes_result_unwraps_provider_wrapper():
    """兼容端点把属性包在 attributes 下时，恢复实体字段顶层结构。"""
    result = _flatten_attributes_result({
        "attributes": {
            "full_name": "妈妈",
            "personality": "隐忍",
            "current_state": {"status": "贫困"},
        },
    })
    assert result == {
        "full_name": "妈妈",
        "personality": "隐忍",
        "current_state_status": "贫困",
    }


def test_flatten_attributes_result_filters_fields_outside_ontology():
    result = _flatten_attributes_result(
        {
            "attributes": {
                "relation_type": "夫妻",
                "description": "继父和妈妈是夫妻",
                "episode_indices": [0],
            },
        },
        {"relation_type", "description"},
    )
    assert result == {
        "relation_type": "夫妻",
        "description": "继父和妈妈是夫妻",
    }


def test_normalize_extracted_json_keeps_attributes_structured():
    """实体提取路径：attributes 保留结构化，嵌套展开，字符串属性原样。"""
    sample = {
        "extracted_entities": [
            {
                "name": "涅朵奇卡",
                "entity_type": "Character",
                "attributes": {
                    "personality": "敏感、早熟",
                    "appearance": {"hair": "黑色"},
                    "family": {"mother": "阿列克桑德拉"},
                    "likes": ["读书"],
                },
                "episode_indices": [0],
            }
        ],
        "extracted_edges": [],
    }
    result = _normalize_extracted_json(sample, {})
    attrs = result["extracted_entities"][0]["attributes"]
    assert attrs["personality"] == "敏感、早熟"
    assert attrs["appearance_hair"] == "黑色"
    assert attrs["family_mother"] == "阿列克桑德拉"
    assert attrs["likes"] == ["读书"]
    # 关键断言：任何属性值都不该是 JSON 字符串（一坨 "{...}"）
    assert not any(
        isinstance(v, str) and v.startswith("{") for v in attrs.values()
    )
