"""Replay fixed relational names without book-specific actor whitelists."""
import pytest

from src.extraction.post_validate import apply_deterministic_fixes
from src.extraction.fact_validator import FactValidator
from src.extraction.diagnostics import new_trace, recording
from src.models.chapter_fact import ChapterFact


@pytest.mark.parametrize("name,kinship,relation", [
    ("沈宁", "父亲", "父女"), ("周航", "母亲", "母子"), ("阿青", "姐姐", "姐弟"),
])
def test_sourced_unique_kinship_identity_survives_all_validation(name, kinship, relation):
    quote = f"{name}扶起{kinship}，替她拉好衣领。"
    fact = ChapterFact(novel_id="qa", chapter_id=3,
        characters=[{"name": name}, {"name": kinship}], present_characters=[name, kinship],
        relationships=[{"person_a": name, "person_b": kinship, "relation_type": relation, "evidence": quote}],
        events=[{"summary": quote, "type": "社交", "participants": [name, kinship]}],
        item_events=[{"item_name": "围巾", "item_type": "物品", "action": "赠予", "actor": name, "recipient": kinship}],
        org_events=[{"org_name": "志愿组", "member": kinship, "action": "加入"}],
        foreshadowing=[{"name": "旧信的来历", "content": "信中提到未解的旧事", "related": [kinship], "seed_evidence": quote}])
    result = FactValidator().validate(apply_deterministic_fixes(fact, quote))
    canonical = f"{name}的{kinship}"
    assert {c.name for c in result.characters} == {name, canonical}
    assert result.present_characters == [name, canonical]
    assert result.relationships[0].person_b == canonical
    assert result.events[0].participants == [name, canonical]
    assert result.item_events[0].recipient == canonical
    assert result.org_events[0].member == canonical
    assert result.foreshadowing[0].related == [canonical]
    assert result.presence_review_needed is False


def test_ambiguous_parent_does_not_invent_an_owner_or_claim_roster_complete():
    quote = "沈宁和周航各自提到父亲。"
    fact = ChapterFact(novel_id="qa", chapter_id=3,
        characters=[{"name": "沈宁"}, {"name": "周航"}, {"name": "父亲"}],
        present_characters=["沈宁", "周航", "父亲"],
        relationships=[{"person_a": name, "person_b": "父亲", "relation_type": "父子", "evidence": quote}
                       for name in ("沈宁", "周航")])
    trace = new_trace("qa", 3, quote, "test")
    with recording(trace):
        result = FactValidator().validate(apply_deterministic_fixes(fact, quote))
    assert not any("的父亲" in c.name for c in result.characters)
    assert result.presence_review_needed
    assert any(stage.get("name") == "父亲" and "removed" in stage["stage"] for stage in trace["stages"])


def test_sourced_relationship_prevents_model_alias_from_collapsing_distinct_people():
    quote = "沈宁递信给周航，两人是同事。"
    fact = ChapterFact(novel_id="qa", chapter_id=3,
        characters=[{"name": "沈宁", "new_aliases": ["周航"]}, {"name": "周航"}],
        present_characters=["沈宁", "周航"],
        relationships=[{"person_a": "沈宁", "person_b": "周航", "relation_type": "同事", "evidence": quote}])
    result = FactValidator().validate(apply_deterministic_fixes(fact, quote))
    assert {c.name for c in result.characters} == {"沈宁", "周航"}
    assert result.present_characters == ["沈宁", "周航"]
    assert result.characters[0].new_aliases == []
