"""A character's estimated future recovery is not a confirmed current state."""
import json

import pytest

from src.extraction.semantic_review import review_source_support, project_semantic_fact
from src.models.chapter_fact import ChapterFact
from src.infra.llm_client import LlmUsage


@pytest.mark.parametrize('claim,source', [
    ('体力耗尽', '宁安现在体力耗尽，三天内怕是恢复不了。'),
    ('已经禁足三天', '宁安已被正式判定禁足三天，今天开始执行。'),
    ('受伤两天了', '宁安受伤两天了，伤口仍未愈。'),
])
def test_confirmed_present_condition_is_not_a_future_estimate(claim, source):
    from src.extraction.semantic_review import _state_contains_estimated_future
    assert not _state_contains_estimated_future(claim, source)


def test_forecast_duration_normalizes_chinese_and_digit_quantities():
    from src.extraction.semantic_review import _state_contains_estimated_future
    assert _state_contains_estimated_future('3天内无法恢复', '三天内怕是无法恢复。')
    assert not _state_contains_estimated_future('3小时后无法恢复', '三天内怕是无法恢复。')


@pytest.mark.asyncio
async def test_estimated_future_duration_cannot_be_approved_as_current_state():
    body = '宁安现在体力耗尽，三天内怕是连一点力气都恢复不了。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        characters=[{'name': '宁安', 'appearance': '体力耗尽，三天内一点力气都恢复不了',
            'appearance_evidence': body, 'appearance_frame': 'current'}])

    class Client:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            if 'states' in kwargs['format']['properties']:
                return {'states': [{'id': c['id'], 'category': 'persistent_state', 'reason': '故意模拟错审'}
                    for c in claims]}, LlmUsage()
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '原文有这几个字',
                'support_line': 1, 'category': 'persistent_state'} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert project_semantic_fact(fact).characters[0].appearance is None
    assert fact.characters[0].appearance == '体力耗尽，三天内一点力气都恢复不了'
