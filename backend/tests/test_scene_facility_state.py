"""Explicit completed lighting changes are different from attempts and darkness guesses."""
import json

import pytest

from src.extraction.semantic_review import review_source_support, project_semantic_fact
from src.models.chapter_fact import ChapterFact
from src.infra.llm_client import LlmUsage


@pytest.mark.asyncio
async def test_completed_light_shutdown_can_be_a_sourced_facility_state():
    body = '宁安关了灯。窗外还有月光。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        scene_contexts=[{'narrative_frame': 'current', 'environment': '关了灯', 'environment_evidence': '宁安关了灯。'}])

    class Client:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '直接明确关灯完成，不推室内全黑',
                'support_line': 1, 'category': 'facility_state' if c['kind']=='environment' else 'other'}for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Client())
    view = project_semantic_fact(fact)
    assert view.scene_contexts[0].environment == '关了灯'
    assert '黑暗' not in view.scene_contexts[0].environment


@pytest.mark.asyncio
async def test_trying_a_switch_does_not_prove_light_state_or_darkness():
    body = '宁安试着按下开关，灯有没有变化他看不清。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        scene_contexts=[{'narrative_frame': 'current', 'environment': '一片黑暗', 'environment_evidence': body}])

    class Client:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            return {'decisions': [{'id': c['id'], 'verdict': 'rejected', 'reason': '仅尝试按钮，结果未明',
                'support_line': 1, 'category': 'character_action' if c['kind']=='environment' else 'other'}for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert project_semantic_fact(fact).scene_contexts == []
