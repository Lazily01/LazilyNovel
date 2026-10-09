import hashlib
import json

import pytest

from src.models.chapter_fact import ChapterFact
from src.extraction.item_review import review_item_facts
from src.infra.llm_client import LlmUsage


def sample():
    return ChapterFact(novel_id="qa",chapter_id=1,characters=[{"name":"甲"},{"name":"乙"}],
        item_events=[{"item_name":"三十元","item_type":"货币","action":"获得","actor":"甲","recipient":"乙","description":"甲给乙三十元"}])


@pytest.mark.asyncio
async def test_giver_receiver_contract_is_repaired_before_independent_verification():
    fact=sample();old=fact.model_dump()
    class Propose:
        async def generate(self,**kwargs):
            data=json.loads(kwargs["prompt"])
            assert data['items'][0]['actor']=="甲"
            return {"decisions":[{"index":0,"reason":"乙真正取得",
                "items":[{"item_name":"三十元","item_type":"货币","action":"获得","actor":"乙","recipient":None,
                          "description":"乙从甲手里拿过三十元","source_line":1}]}]},LlmUsage(2,1,3)
    result=await review_item_facts(fact,"乙从甲手里拿过三十元。",Propose())
    assert result.complete and result.usage.total_tokens==3
    assert fact.item_events[0].actor=="乙"and fact.item_events[0].recipient is None
    assert old['item_events'][0]['actor']=="甲"


@pytest.mark.asyncio
async def test_invalid_transfer_proposal_preserves_paid_input():
    fact=sample();old=fact.model_dump()
    class Bad:
        calls=0
        async def generate(self,**kwargs):
            self.calls+=1
            return {"decisions":[{"index":0,"reason":"误把给出当获得","items":[{**old['item_events'][0],"source_line":1}]}]},LlmUsage(1,1,2)
    client=Bad()
    result=await review_item_facts(fact,"乙从甲手里拿过三十元。",client)
    assert not result.complete and client.calls==2 and result.usage.total_tokens==4
    assert fact.model_dump()==old


@pytest.mark.asyncio
async def test_unresolved_recorded_actor_uses_null_without_inventing_attendance():
    body = '宁安正在看旧录像，画面里一个陌生人提着塑料袋。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, characters=[{'name': '宁安'}],
        present_characters=['宁安'], item_events=[{'item_name': '塑料袋', 'item_type': '容器',
            'action': '出现', 'actor': None, 'description': '旧录像中陌生人提着的袋子'}])

    class Client:
        calls = 0
        async def generate(self, **kwargs):
            self.calls += 1
            props = kwargs['format']['properties']['decisions']['items']['properties']['items']['items']['properties']
            assert set(props['actor']['enum']) == {None, '宁安'}
            assert set(props['recipient']['enum']) == {None, '宁安'}
            if self.calls == 2:
                errors = json.loads(kwargs['prompt'])['protocol_errors']
                assert errors[0]['field'] == 'actor' and errors[0]['provided'] == '陌生人'
            return {'decisions': [{'index': 0, 'reason': '匿名旧影像不是当前在场人物', 'items': [{
                'item_name': '塑料袋', 'item_type': '容器', 'action': '出现',
                'actor': '陌生人' if self.calls == 1 else None, 'recipient': None,
                'description': '旧录像中陌生人提着的塑料袋，未见真实交接', 'source_line': 1}]}]}, LlmUsage(1,1,2)

    client = Client()
    result = await review_item_facts(fact, body, client)
    assert result.complete and client.calls == 2 and result.usage.total_tokens == 4
    assert fact.item_events[0].actor is None and fact.present_characters == ['宁安']


@pytest.mark.asyncio
async def test_recorded_item_description_preserves_source_not_just_picture_quality():
    body = '宁安正在看昨天的走廊录像，画面中有人提着一个袋子。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, characters=[{'name': '宁安'}],
        item_events=[{'item_name': '袋子', 'item_type': '容器', 'action': '出现', 'description': '画质不清的袋子'}])

    class Client:
        async def generate(self, **kwargs):
            assert '仅写画质或actor=null不足以限定发生层' in kwargs['system']
            return {'decisions': [{'index': 0, 'reason': '只见于旧录像', 'items': [{
                'item_name': '袋子', 'item_type': '容器', 'action': '出现', 'actor': None,
                'recipient': None, 'description': '昨天的走廊录像中陌生人提着的袋子',
                'source_line': 1}]}]}, LlmUsage()

    result = await review_item_facts(fact, body, Client())
    assert result.complete
    assert '昨天的走廊录像' in fact.item_events[0].description
