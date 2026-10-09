"""One canonical person must remain the same across all fact consumers."""
from src.extraction.name_resolver import NameResolver
from src.models.chapter_fact import ChapterFact


def test_person_alias_propagates_to_holder_recipient_membership_and_related_entities():
    resolver = NameResolver()
    resolver.accumulate_from_chapter(ChapterFact(novel_id="qa", chapter_id=1,
        characters=[{"name": "沈青", "new_aliases": ["小青"]}]))
    fact = ChapterFact(novel_id="qa", chapter_id=2,
        characters=[{"name": "小青"}], present_characters=["小青"],
        relationships=[{"person_a": "小青", "person_b": "周宁", "relation_type": "同事"}],
        events=[{"summary": "小青递出信封", "type": "社交", "participants": ["小青"]}],
        item_events=[{"item_name": "信封", "item_type": "物品", "action": "赠予",
                      "actor": "小青", "recipient": "周宁"},
                     {"item_name": "钥匙", "item_type": "物品", "action": "获得",
                      "actor": "周宁", "recipient": "小青"}],
        org_events=[{"org_name": "档案组", "member": "小青", "action": "加入"}],
        foreshadowing=[{"name": "信封的来历", "related": ["小青", "沈青"]}],
        new_concepts=[{"name": "暗号", "category": "术语", "related": ["小青"]}])
    result = resolver.resolve(fact)
    assert result.characters[0].name == "沈青"
    assert result.present_characters == ["沈青"]
    assert result.relationships[0].person_a == "沈青"
    assert result.events[0].participants == ["沈青"]
    assert result.item_events[0].actor == "沈青"
    assert result.item_events[1].recipient == "沈青"
    assert result.item_events[0].recipient == "周宁"
    assert result.org_events[0].member == "沈青"
    assert result.foreshadowing[0].related == ["沈青"]
    assert result.new_concepts[0].related == ["沈青"]
