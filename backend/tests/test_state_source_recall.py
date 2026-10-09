import hashlib
import json

import pytest

from src.extraction.state_review import review_character_states
from src.models.chapter_fact import ChapterFact
from src.infra.llm_client import LlmUsage


def fixture():
    body="医生扶着床沿。老太太的毒还在。"
    fact=ChapterFact(novel_id="qa",chapter_id=1,source_digest=hashlib.sha256(body.encode()).hexdigest(),
        present_characters=["医生","老太太"],characters=[{"name":"医生","appearance":"扶着床沿"}],
        local_participants=[{"name":"老太太","presence_frame":"current","presence_evidence":body,"appearance":"睡过去了"}])
    return fact,body


@pytest.mark.asyncio
async def test_source_state_recall_keeps_real_patient_condition_not_doctor_action():
    fact,body=fixture()
    class Reader:
        async def generate(self,**kwargs):
            return {"states":[{"name":"医生","value":None,"source_line":None,"category":"none","reason":"无持续处境"},
                {"name":"老太太","value":"毒还在","source_line":2,"category":"persistent_state","reason":"有当前病情"}]},LlmUsage(2,1,3)
    result=await review_character_states(fact,body,Reader())
    assert result.complete and result.usage.total_tokens==3
    assert fact.characters[0].appearance is None
    assert fact.local_participants[0].appearance=="毒还在"
    assert fact.local_participants[0].appearance_evidence=="老太太的毒还在。"


@pytest.mark.asyncio
async def test_verified_alias_source_occurrences_reach_final_state_reader():
    body = '沈宁走进了门。\n“沈宁，坐下。”\n我在门边扶住了墙。\n我失去了知觉。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, present_characters=['沈宁'],
        characters=[{'name': '沈宁', 'new_aliases': ['我'], 'presence_frame': 'current', 'presence_evidence': body.splitlines()[0]}])

    class Reader:
        async def generate(self, **kwargs):
            character = json.loads(kwargs['prompt'])['characters'][0]
            assert {'line': 4, 'text': '我失去了知觉。'} in character['literal_occurrences']
            return {'states': [{'name': '沈宁', 'value': '失去知觉', 'source_line': 4,
                'category': 'persistent_state', 'reason': '已验证叙述者指代的章末处境'}]}, LlmUsage()

    result = await review_character_states(fact, body, Reader())
    assert result.complete and fact.characters[0].appearance == '失去知觉'


@pytest.mark.asyncio
async def test_missing_subject_protocol_cannot_erase_other_paid_states():
    fact,body=fixture();before=fact.model_dump()
    class Reader:
        calls=0
        async def generate(self,**kwargs):
            self.calls+=1
            return {"states":[{"name":"医生","value":None,"source_line":None,"category":"none","reason":"漏病人"}]},LlmUsage(1,1,2)
    reader=Reader();result=await review_character_states(fact,body,reader)
    assert not result.complete and reader.calls==2 and result.usage.total_tokens==4
    assert fact.model_dump()==before


@pytest.mark.asyncio
async def test_semantic_condition_proposal_keeps_exact_source_for_independent_review():
    body = '宁安翻了个身，又睡沉了。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, present_characters=['宁安'],
        characters=[{'name': '宁安', 'presence_evidence': body, 'presence_frame': 'current'}])

    class Client:
        async def generate(self, **kwargs):
            return {'states': [{'name': '宁安', 'value': '睡着', 'source_line': 1,
                'category': 'persistent_state', 'reason': '原文明说睡沉'}]}, LlmUsage()

    result = await review_character_states(fact, body, Client())
    assert result.complete
    assert fact.characters[0].appearance == '睡着'
    assert fact.characters[0].appearance_evidence == body
    assert fact.semantic_reviews is None  # Proposal is never self-certified.


@pytest.mark.asyncio
async def test_mixed_future_estimate_gets_one_source_repair_for_the_true_present_condition():
    body = '宁安现在体力耗尽，三天内怕是恢复不了。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, present_characters=['宁安'],
        characters=[{'name': '宁安', 'presence_evidence': body, 'presence_frame': 'current'}])

    class Client:
        calls = 0
        async def generate(self, **kwargs):
            self.calls += 1
            if self.calls == 2:
                assert json.loads(kwargs['prompt'])['protocol_errors']
            return {'states': [{'name': '宁安', 'value': '体力耗尽，三天内恢复不了' if self.calls == 1 else '体力耗尽',
                'source_line': 1, 'category': 'persistent_state', 'reason': '当前耗尽但未来只是估计'}]}, LlmUsage(1,1,2)

    client = Client()
    result = await review_character_states(fact, body, client)
    assert result.complete and client.calls == 2 and result.usage.total_tokens == 4
    assert fact.characters[0].appearance == '体力耗尽'
    assert fact.semantic_reviews is None
