"""Tests for deterministic post-extraction validation (post_validate.py)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis_engine"))

from src.extraction.post_validate import (  # noqa: E402
    _looks_like_descriptive_phrase,
    apply_deterministic_fixes,
)
from src.models.chapter_fact import (  # noqa: E402
    ChapterFact,
    CharacterFact,
    LocationFact,
    RelationshipFact,
    SpatialRelationship,
)


def _fact(**overrides) -> ChapterFact:
    base = dict(chapter_id=1, novel_id="n1")
    base.update(overrides)
    return ChapterFact.model_validate(base)


def test_contains_direction_swap():
    fact = _fact(
        locations=[
            LocationFact(name="彼得堡", type="城市"),
            LocationFact(name="楼顶间", type="住所"),
        ],
        spatial_relationships=[
            SpatialRelationship(
                source="楼顶间", target="彼得堡", relation_type="contains",
                value="", confidence="high",
            ),
        ],
    )
    apply_deterministic_fixes(fact)
    sr = fact.spatial_relationships[0]
    assert sr.source == "彼得堡"
    assert sr.target == "楼顶间"
    assert sr.confidence == "low"


def test_contains_correct_direction_untouched():
    fact = _fact(
        locations=[LocationFact(name="花果山", type="山"),
                   LocationFact(name="水帘洞", type="洞")],
        spatial_relationships=[
            SpatialRelationship(
                source="花果山", target="水帘洞", relation_type="contains",
                value="", confidence="high",
            ),
        ],
    )
    apply_deterministic_fixes(fact)
    assert fact.spatial_relationships[0].source == "花果山"
    assert fact.spatial_relationships[0].confidence == "high"


def test_contains_equal_level_untouched():
    """府(4) vs 寺(4) — same level, no swap (avoid false positives)."""
    fact = _fact(
        spatial_relationships=[
            SpatialRelationship(
                source="开封府", target="相国寺", relation_type="contains",
                value="", confidence="medium",
            ),
        ],
    )
    apply_deterministic_fixes(fact)
    assert fact.spatial_relationships[0].source == "开封府"


def test_relation_type_normalization():
    fact = _fact(relationships=[
        RelationshipFact(person_a="甲", person_b="乙", relation_type="求助者与资助者"),
        RelationshipFact(person_a="丙", person_b="丁", relation_type="师生"),
        RelationshipFact(person_a="戊", person_b="己", relation_type="朋友"),
    ])
    apply_deterministic_fixes(fact)
    types = [r.relation_type for r in fact.relationships]
    assert types == ["救助", "师徒", "朋友"]


def test_self_relation_dropped():
    fact = _fact(relationships=[
        RelationshipFact(person_a="甲", person_b="乙", relation_type="同一人"),
        RelationshipFact(person_a="甲", person_b="丙", relation_type="父子"),
    ])
    apply_deterministic_fixes(fact)
    assert len(fact.relationships) == 1
    assert fact.relationships[0].relation_type == "父子"


def test_unknown_relation_type_kept():
    fact = _fact(relationships=[
        RelationshipFact(person_a="甲", person_b="乙", relation_type="宿敌"),
    ])
    apply_deterministic_fixes(fact)
    assert fact.relationships[0].relation_type == "宿敌"


def test_descriptive_location_filtered():
    fact = _fact(locations=[
        LocationFact(name="六层的巨大房子的屋顶下", type="住所"),
        LocationFact(name="县里", type="城镇"),
        LocationFact(name="彼得堡", type="城市"),
    ])
    apply_deterministic_fixes(fact)
    names = [l.name for l in fact.locations]
    assert names == ["彼得堡"]


def test_spatial_relation_with_descriptive_endpoint_demoted():
    fact = _fact(
        locations=[LocationFact(name="小巷", type="街道")],
        spatial_relationships=[
            SpatialRelationship(
                source="熏黑的小房间", target="小巷", relation_type="contains",
                value="", confidence="high",
            ),
        ],
    )
    apply_deterministic_fixes(fact)
    # 新规则：端点不在同章地点表 → 直接剔除（旧行为是降 confidence）
    assert len(fact.spatial_relationships) == 0


def test_composite_relation_type_split():
    fact = _fact(relationships=[
        RelationshipFact(person_a="甲", person_b="乙", relation_type="主仆/医患"),
    ])
    apply_deterministic_fixes(fact)
    assert fact.relationships[0].relation_type == "主仆"


def test_annotation_alias_removed():
    fact = _fact(characters=[
        {"name": "王二", "new_aliases": ["我", "王二注", "李麻子"]},
    ])
    apply_deterministic_fixes(fact)
    assert fact.characters[0].new_aliases == ["我", "李麻子"]


def test_normal_alias_kept():
    fact = _fact(characters=[
        {"name": "王二", "new_aliases": ["王老二"]},
    ])
    apply_deterministic_fixes(fact)
    assert fact.characters[0].new_aliases == ["王老二"]


def test_world_declaration_region_division_facilities_dropped():
    fact = _fact(world_declarations=[
        {"declaration_type": "region_division",
         "content": {"parent": "中国", "children": ["城里", "农村", "丝厂", "学校"]},
         "narrative_evidence": "x", "confidence": "medium"},
        {"declaration_type": "region_division",
         "content": {"parent": "中国", "children": ["丝厂", "机械厂"]},
         "narrative_evidence": "x", "confidence": "medium"},
    ])
    apply_deterministic_fixes(fact)
    assert len(fact.world_declarations) == 1
    # "城里" 是泛称（尾字"里"非行政后缀）也被剔除，只保留真正的行政区域
    assert fact.world_declarations[0].content["children"] == ["农村"]


def test_world_declaration_invalid_direction_dropped():
    fact = _fact(world_declarations=[
        {"declaration_type": "region_position",
         "content": {"region_name": "农村", "direction": "outside"},
         "narrative_evidence": "x", "confidence": "medium"},
        {"declaration_type": "region_position",
         "content": {"region_name": "城里", "direction": "center"},
         "narrative_evidence": "x", "confidence": "medium"},
    ])
    apply_deterministic_fixes(fact)
    assert len(fact.world_declarations) == 1
    assert fact.world_declarations[0].content["direction"] == "center"


def test_looks_like_descriptive_phrase():
    assert _looks_like_descriptive_phrase("六层的巨大房子的屋顶下")
    assert _looks_like_descriptive_phrase("县里")
    assert _looks_like_descriptive_phrase("一个破旧山洞")
    assert not _looks_like_descriptive_phrase("彼得堡")
    assert not _looks_like_descriptive_phrase("花果山")
    assert not _looks_like_descriptive_phrase("汉口")
    assert _looks_like_descriptive_phrase("")  # empty name is invalid


# ── 引文块出处校验（第 4 章护官符实测）────────────────────────────────
# 原文样式：正文顶格，谚语/判词成块缩进。
_HONGLOU_CH4_TAIL = """
    贾不假，白玉为堂金作马．
    阿房宫，三百里，住不下金陵一个史．
    东海缺少白玉床，龙王来请金陵王．
    丰年好大雪，珍珠如土金如铁．
"""


def test_verse_only_location_dropped():
    """护官符里的 `阿房宫`/`东海` 是韵语典故，不是场景地点。"""
    text = "却说黛玉同姊妹们至王夫人处，见王夫人与兄嫂处的来使计议家务．" + _HONGLOU_CH4_TAIL
    fact = _fact(locations=[
        LocationFact(name="王夫人处", type="住所"),
        LocationFact(name="应天府", type="城市"),
        LocationFact(name="阿房宫", type="建筑"),
        LocationFact(name="东海", type="海域"),
    ])
    apply_deterministic_fixes(fact, text)
    assert [loc.name for loc in fact.locations] == ["王夫人处", "应天府"]


def test_verse_filter_needs_text_and_keeps_narrative_lines():
    """不传原文时行为不变；正文里的同名地点不会被误删。"""
    fact = _fact(locations=[LocationFact(name="东海", type="海域")])
    apply_deterministic_fixes(fact)  # 无原文 → 不做出处校验
    assert [loc.name for loc in fact.locations] == ["东海"]

    narrative = "龙王住在东海，那日东海风浪大作．"
    apply_deterministic_fixes(fact, narrative)
    assert [loc.name for loc in fact.locations] == ["东海"]


def test_verse_filter_demotes_spatial_relation():
    text = "话说众人闲谈．" + _HONGLOU_CH4_TAIL
    fact = _fact(
        locations=[LocationFact(name="阿房宫", type="建筑")],
        spatial_relationships=[SpatialRelationship(
            source="阿房宫", target="金陵", relation_type="contains",
            value="", confidence="high",
        )],
    )
    apply_deterministic_fixes(fact, text)
    assert fact.locations == []
    assert fact.spatial_relationships[0].confidence == "low"


def test_absence_is_not_a_persistent_appearance_state():
    fact = _fact(characters=[CharacterFact(
        name="矮壮男人",
        appearance="未出场，仅被江砚回忆提及",
        appearance_evidence="矮壮男人那句话在他脑子里转了一圈",
        appearance_frame="current",
    )])
    apply_deterministic_fixes(fact, "矮壮男人那句话在他脑子里转了一圈")
    character = fact.characters[0]
    assert character.appearance is None
    assert character.appearance_evidence == ""
    assert character.appearance_frame == "unknown"
