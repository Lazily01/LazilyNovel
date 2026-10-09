from src.extraction.chapter_fact_extractor.identity_review import apply_identities
from src.models.chapter_fact import ChapterFact


def test_explicit_narrator_identity_also_unifies_qualified_relative_references():
    body = "母亲叫我：小宁。小宁就是我的名字。爸爸和父亲指的是同一个人。"
    fact = ChapterFact(novel_id="qa", chapter_id=2, present_characters=["我", "小宁", "我的父亲", "小宁的父亲", "爸爸"],
        characters=[{"name": name} for name in ["我", "小宁", "我的父亲", "小宁的父亲", "爸爸"]])
    apply_identities(fact, [{"canonical": "小宁", "aliases": ["我"], "evidence": body},
        {"canonical": "小宁的父亲", "aliases": ["爸爸"], "evidence": body}], body)
    assert {value.name for value in fact.characters} == {"小宁", "小宁的父亲"}
    assert set(fact.present_characters) == {"小宁", "小宁的父亲"}


def test_sourced_distinct_person_relation_prevents_identity_merge_and_no_fake_quote():
    body = "周航是沈宁的哥哥。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[{"name": "周航"}, {"name": "沈宁"}],
        relationships=[{"person_a": "周航", "person_b": "沈宁", "relation_type": "兄弟", "evidence": body}])
    apply_identities(fact, [{"canonical": "周航", "aliases": ["沈宁"], "evidence": body}], body)
    assert len(fact.characters) == 2
    apply_identities(fact, [{"canonical": "周航", "aliases": ["沈宁"], "evidence": "书外猜测"}], body)
    assert len(fact.characters) == 2


def test_explicit_identity_can_resolve_a_chapter_local_relative_to_existing_person():
    body = "我叫周宁。妈妈一直跟我住在一起，这个妈妈就是我的母亲。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[{"name": "周宁"}, {"name": "妈妈"}],
        local_participants=[{"name": "我的母亲", "location_observations": [{"location": "家", "evidence": body, "narrative_frame": "current"}]}])
    apply_identities(fact, [{"canonical": "妈妈", "aliases": ["我的母亲"], "evidence": "", "evidence_line": 1}], body)
    assert fact.local_participants == []
    assert [value.name for value in fact.characters].count("妈妈") == 1


def test_explicit_narrative_name_and_parent_child_anchor_do_not_depend_on_model_alias_update():
    body = "她把我的名字，林宁，改成小名阿宁。爸爸是我的父亲；妈妈是他的妻子。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, present_characters=["我", "阿宁", "爸爸", "阿宁的父亲"],
        characters=[{"name": "我"}, {"name": "阿宁", "new_aliases": ["林宁"]}, {"name": "爸爸"}, {"name": "阿宁的父亲"}, {"name": "妈妈"}],
        relationships=[{"person_a": "爸爸", "person_b": "我", "relation_type": "父女", "evidence": body},
                       {"person_a": "爸爸", "person_b": "妈妈", "relation_type": "夫妻", "evidence": body}])
    apply_identities(fact, [], body)
    assert {value.name for value in fact.characters}.issuperset({"阿宁", "阿宁的父亲"})
    assert "我" not in {value.name for value in fact.characters}
    assert "爸爸" not in {value.name for value in fact.characters}
