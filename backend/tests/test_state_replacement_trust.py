"""Source-literal replacement proposals need their own independent verdict."""
import json

import pytest

from src.models.chapter_fact import ChapterFact
from src.extraction.semantic_review import review_source_support, project_semantic_fact
from src.infra.llm_client import LlmUsage


@pytest.mark.parametrize('quote', [
    '宁安替自己搭脉，说：“我元气大伤，得歇几天。”',
    '宁安搭了搭脉。元气大伤让宁安眼前发黑。',
])
def test_clinician_can_have_a_directly_stated_personal_condition(quote):
    from src.extraction.semantic_review import _diagnosis_is_about_patient
    assert not _diagnosis_is_about_patient('宁安', '元气大伤', quote)


@pytest.mark.asyncio
async def test_identical_replacement_cannot_add_a_conflicting_duplicate_review():
    body = '宁安的伤仍未愈。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        characters=[{'name': '宁安', 'appearance': '宁安的伤仍未愈',
            'appearance_frame': 'current', 'appearance_evidence': body}])

    class Client:
        calls = 0

        async def generate(self, **kwargs):
            self.calls += 1
            claims = json.loads(kwargs['prompt'])['claims']
            if 'states' in kwargs['format']['properties']:
                return {'states': [{'id': c['id'], 'category': 'persistent_state', 'reason': '伤未愈'}
                    for c in claims]}, LlmUsage()
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '原文明示',
                'support_line': 1, 'category': 'persistent_state', 'replacement_claim': c['claim'],
                'replacement_line': 1, 'replacement_category': 'persistent_state'} for c in claims]}, LlmUsage()

    client = Client()
    await review_source_support(fact, body, client)
    assert client.calls == 2
    assert len({r.claim_id for r in fact.semantic_reviews}) == len(fact.semantic_reviews)


@pytest.mark.asyncio
async def test_guessed_replacement_cannot_self_certify_by_echoing_a_real_sentence():
    body = '宁安想：宁安的伤也许好了。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        characters=[{'name': '宁安', 'appearance': '伤好了，站在门口',
            'appearance_frame': 'current', 'appearance_evidence': body}])

    class Client:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            if 'states' in kwargs['format']['properties']:
                return {'states': [{'id': c['id'], 'category': 'inference', 'reason': '只是自己猜测'}
                    for c in claims]}, LlmUsage()
            return {'decisions': [{'id': c['id'], 'verdict': 'rejected',
                'reason': '只是猜测且混合位置', 'support_line': 1, 'category': 'temporary_action',
                'replacement_claim': '宁安的伤也许好了', 'replacement_line': 1,
                'replacement_category': 'persistent_state'} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert project_semantic_fact(fact).characters[0].appearance is None
    assert fact.characters[0].appearance == '伤好了，站在门口'


@pytest.mark.asyncio
async def test_clinician_diagnosis_is_not_the_speakers_own_condition():
    body = '病人躺在床上。\n宁安伸手搭了搭脉，说：“元气大伤，休养几天。”'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        characters=[{'name': '宁安', 'appearance': '元气大伤',
            'appearance_frame': 'current', 'appearance_evidence': body.splitlines()[1]}])

    class MistakenClient:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            if 'states' in kwargs['format']['properties']:
                return {'states': [{'id': c['id'], 'category': 'persistent_state', 'reason': '错误夹具'}
                    for c in claims]}, LlmUsage()
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '有同句人名',
                'support_line': 2, 'category': 'persistent_state'} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, MistakenClient())
    assert project_semantic_fact(fact).characters[0].appearance is None
