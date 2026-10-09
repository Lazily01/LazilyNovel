"""Complete member coverage hides redundant roster groups, not group actions."""
import hashlib
import json
import pytest

from src.models.chapter_fact import ChapterFact, FactSemanticReview
from src.extraction.semantic_review import claim_id, claim_identity, collect_claims, MEMORY_CONTRACT_VERSION
from app.services.writing_context import chapter_local_characters


BODY="两个乡下人向宁安招手。宁安认出他们：一个是阿方，一个是根龙。阿方笑了，根龙点头。"
GROUP="两个乡下人（第1章未实名）"


def covered_fact(complete=True):
    fact=ChapterFact(novel_id="qa",chapter_id=1,memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_digest=hashlib.sha256(BODY.encode()).hexdigest(),source_review_complete=True,
        present_characters=["宁安","阿方","根龙",GROUP],
        characters=[{"name":"宁安"},{"name":"阿方"},{"name":"根龙"}],
        local_participants=[{"name":GROUP,"presence_frame":"current","presence_evidence":BODY}],
        events=[{"summary":"两个乡下人一起招手","type":"社交","actor":GROUP,"participants":[GROUP],"evidence":BODY,"narrative_frame":"current"}])
    fact.semantic_reviews=[FactSemanticReview(claim_id=c["id"],**{k:v for k,v in c.items()if k!="id"},
        verdict="supported",support_evidence=BODY)for c in collect_claims(fact)]
    members=["阿方","根龙"] if complete else ["阿方"]
    identity=claim_identity("group_coverage",json.dumps(members,ensure_ascii=False),BODY,subject=GROUP,narrative_frame="current")
    fact.semantic_reviews.append(FactSemanticReview(claim_id=claim_id(identity),**identity,
        verdict="supported",category="complete_members"if complete else"partial_members",support_evidence=BODY))
    return fact


def test_only_complete_source_verified_members_remove_duplicate_group_card():
    fact=covered_fact()
    assert chapter_local_characters(BODY,fact)==[]
    assert fact.events[0].actor==GROUP
    assert GROUP in fact.present_characters


def test_partial_membership_does_not_hide_the_rest_of_the_group():
    assert [c['name']for c in chapter_local_characters(BODY,covered_fact(False))]==[GROUP]


def test_twenty_members_cannot_be_misread_as_two():
    from src.extraction.local_participants import explicit_group_count
    assert explicit_group_count("二十个护工（第1章未实名）")==20
    assert explicit_group_count("十二位医生")==12


@pytest.mark.asyncio
async def test_writer_attendance_hides_covered_group_but_keeps_the_paid_event(monkeypatch):
    from app.services import memory_facts
    from src.services import foreshadowing_service
    fact = covered_fact()

    async def facts(*args, **kwargs):
        assert kwargs['verified_only'] is True
        return [fact]

    async def sources(*args, **kwargs):
        return {1: BODY}

    monkeypatch.setattr(memory_facts, '_load_chapter_facts', facts)
    monkeypatch.setattr(foreshadowing_service, '_load_source_texts', sources)
    assert await memory_facts.get_chapter_participants(1, 1, verified_only=True) == {'宁安', '阿方', '根龙'}
    assert fact.events[0].actor == GROUP
    assert GROUP in fact.present_characters
