"""A malformed optional alias edge cannot erase correctly sourced attendance."""
import pytest

from src.extraction.participant_review import review_participants
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ChapterFact


@pytest.mark.asyncio
async def test_invalid_attribute_alias_is_dropped_after_one_repair_without_losing_person():
    body = '司机停下车。\n“留我的名，姓陈。”'
    fact = ChapterFact(novel_id='qa', chapter_id=1)

    class Client:
        calls = 0

        async def generate(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return {'participants': [{'reference': '司机', 'source_id': 'S0001'},
                    {'reference': '姓陈', 'source_id': 'S0002'}]}, LlmUsage(1, 1, 2)
            decisions = [{'id': i, 'narrative_frame': 'current', 'participation': 'communicating',
                'identity_kind': 'unnamed', 'support_source_id': 'S0002', 'current_source_id': 'S0002',
                'identity_source_id': None, 'existing_candidate': None, 'same_identity': False,
                'reason': '实际司机说话，姓氏只是属性'} for i in range(2)]
            return {'decisions': decisions, 'coreferences': [{'reference_id': 1, 'target_id': 0,
                'basis': 'direct_reference', 'evidence_source_ids': ['S0002'],
                'scene_start_source_id': 'S0002', 'scene_end_source_id': 'S0002',
                'scene_count_source_id': None}]}, LlmUsage(1, 1, 2)

    client = Client()
    result = await review_participants(fact, body, client)
    assert result.complete and client.calls == 3
    assert fact.present_characters == ['司机（第1章未实名）']
    assert fact.local_participants[0].new_aliases == []
    assert result.usage.total_tokens == 6
