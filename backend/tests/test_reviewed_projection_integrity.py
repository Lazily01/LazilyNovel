"""A reviewed read projection may discard facts, never invent new assertions."""
from src.extraction.semantic_review import collect_claims, project_semantic_fact, MEMORY_CONTRACT_VERSION
from src.models.chapter_fact import ChapterFact, FactSemanticReview


def reviewed(**fields):
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
                       source_review_complete=True, **fields)
    fact.semantic_reviews = [FactSemanticReview(claim_id=c["id"],
        **{k:v for k,v in c.items() if k != "id"}, verdict="supported",
        support_evidence=c["evidence"], category="other") for c in collect_claims(fact)]
    return fact


def test_context_supported_location_is_not_erased_by_short_action_quote():
    fact = reviewed(events=[{"summary":"角色甲点头", "type":"社交", "actor":"角色甲",
        "location":"屋内", "evidence":"他点了点头。", "narrative_frame":"current"}])
    assert project_semantic_fact(fact).events[0].location == "屋内"


def test_photo_claim_is_not_rewritten_after_verdict():
    fact = reviewed(characters=[{"name":"角色甲"}], foreshadowing=[{
        "name":"旧照片", "content":"照片中角色甲站在河边的来历", "status":"pending",
        "seed_evidence":"那是他亲手拍摄的旧照。"}])
    assert project_semantic_fact(fact).foreshadowing[0].content == fact.foreshadowing[0].content


def test_negated_contains_text_cannot_silently_reverse_reviewed_structure():
    fact = reviewed(spatial_relationships=[{"source":"屋内", "target":"柜子",
        "relation_type":"contains", "value":"柜子并不包含屋内", "narrative_evidence":"柜子并不包含屋内。"}])
    projected = project_semantic_fact(fact)
    assert projected.spatial_relationships[0].source == "屋内"


def test_contradictory_contains_is_removed_without_rewriting_paid_record():
    fact = reviewed(spatial_relationships=[{"source":"房间", "target":"住宅",
        "relation_type":"contains", "value":"住宅包含房间"}])
    assert project_semantic_fact(fact).spatial_relationships == []
    assert fact.spatial_relationships[0].source == "房间"


def test_qualified_building_cannot_contain_its_whole_estate():
    fact = reviewed(spatial_relationships=[{"source":"幸福里小区六号楼", "target":"幸福里小区",
        "relation_type":"contains", "value":"六号楼属于幸福里小区"}])
    assert project_semantic_fact(fact).spatial_relationships == []


def test_room_at_a_building_floor_cannot_contain_the_building():
    fact = reviewed(spatial_relationships=[{"source":"大厅", "target":"大楼",
        "relation_type":"contains", "value":"大厅位于大楼三十六楼"}])
    assert project_semantic_fact(fact).spatial_relationships == []


def test_rejected_alias_cannot_authorize_an_attitude_target():
    fact = reviewed(present_characters=["角色甲", "角色乙"], characters=[
        {"name":"角色甲", "attitudes":[{"target":"假名", "label":"戒备",
          "evidence":"角色甲盯着角色乙。", "narrative_frame":"current"}]},
        {"name":"角色乙", "new_aliases":["假名"]}])
    for review in fact.semantic_reviews:
        if review.kind == "identity":
            review.verdict = "rejected"
    assert project_semantic_fact(fact).characters[0].attitudes == []


def test_directly_identified_attitude_object_need_not_be_present():
    fact = reviewed(present_characters=["角色甲"],characters=[{"name":"角色甲",
        "attitudes":[{"target":"角色乙","label":"感激","evidence":"角色甲仍十分感激角色乙。",
                      "narrative_frame":"current"}]}])
    assert project_semantic_fact(fact).characters[0].attitudes[0].target == "角色乙"
