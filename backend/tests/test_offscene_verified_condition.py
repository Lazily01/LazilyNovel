"""Verified current conditions are distinct from physical attendance."""
import hashlib

import pytest

from src.models.chapter_fact import ChapterFact, FactSemanticReview
from src.extraction.semantic_review import collect_claims, MEMORY_CONTRACT_VERSION, project_semantic_fact
from app.services import memory_facts


@pytest.mark.asyncio
async def test_narrator_confirmed_offscene_custody_updates_world_state_without_attendance(monkeypatch):
    body = '宁安正在院子里等候。林悦仍被关押在城东监狱，尚未释放。'
    fact = ChapterFact(novel_id='qa', chapter_id=2,
        source_digest=hashlib.sha256(body.encode()).hexdigest(), memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True, present_characters=['宁安'],
        characters=[{'name': '宁安', 'presence_frame': 'current', 'presence_evidence': body},
            {'name': '林悦', 'appearance': '仍被关押', 'appearance_frame': 'current',
             'appearance_evidence': '林悦仍被关押在城东监狱，尚未释放。'}])
    fact.semantic_reviews = [FactSemanticReview(claim_id=c['id'], **{k:v for k,v in c.items()if k!='id'},
        verdict='supported', category='persistent_state' if c['kind']=='state' else 'other', support_evidence=body)
        for c in collect_claims(fact)]

    async def loaded(*args, **kwargs):
        return [project_semantic_fact(fact)]

    async def corrections(*args, **kwargs):
        return []

    monkeypatch.setattr(memory_facts, '_load_chapter_facts', loaded)
    monkeypatch.setattr(memory_facts, '_load_fact_corrections', corrections)
    conditions = await memory_facts.get_character_conditions(1, ['林悦'], chapter_end=2, verified_only=True)
    assert conditions and conditions[0]['condition'] == '仍被关押'
    assert '林悦' not in project_semantic_fact(fact).present_characters


@pytest.mark.parametrize('frame,verdict', [('reported', 'supported'), ('flashback', 'supported'), ('current', 'rejected')])
def test_unconfirmed_or_noncurrent_offscene_state_cannot_become_current(frame, verdict):
    fact = ChapterFact(novel_id='qa', chapter_id=2, source_digest='current',
        memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True,
        present_characters=[], characters=[{'name': '林悦', 'appearance': '仍被关押',
            'appearance_frame': frame, 'appearance_evidence': '宁安听说林悦被关押。'}])
    fact.semantic_reviews = [FactSemanticReview(claim_id=c['id'], **{k:v for k,v in c.items()if k!='id'},
        verdict=verdict, category='persistent_state', support_evidence=c['evidence']) for c in collect_claims(fact)]
    view = project_semantic_fact(fact)
    assert not memory_facts._is_current_character_state(view, view.characters[0])
