"""An earlier relationship is not the latest relationship after an explicit end."""
import json
import hashlib

import pytest

from src.models.chapter_fact import ChapterFact
from src.extraction.semantic_review import review_source_support, project_semantic_fact, review_complete
from src.infra.llm_client import LlmUsage


@pytest.mark.asyncio
async def test_explicit_former_spouse_cannot_support_current_spouse_by_short_substring():
    body = '宁安发现林悦是他的前妻。两人当年上午登记结婚，下午已经离婚。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        relationships=[{'person_a':'宁安','person_b':'林悦','relation_type':'夫妻',
            'evidence':'宁安发现林悦是他的前妻。'}])

    class Mistaken:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            return {'decisions':[{'id':c['id'],'verdict':'supported','reason':'曾经结过婚',
                'support_line':1,'category':'other'}for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Mistaken())
    assert project_semantic_fact(fact).relationships == []
    assert fact.relationships[0].relation_type == '夫妻'


@pytest.mark.asyncio
async def test_source_relation_change_is_a_proposal_not_a_self_certified_fact():
    from src.extraction.relationship_review import review_relationship_facts
    body = '宁安发现林悦是他的前妻。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, relationships=[{
        'person_a':'宁安','person_b':'林悦','relation_type':'夫妻','evidence':body}])

    class Client:
        async def generate(self, **kwargs):
            return {'decisions':[{'index':0,'relation_type':'前夫妻','source_line':1,'reason':'原文明示前妻'}]}, LlmUsage(2,1,3)

    result = await review_relationship_facts(fact, body, Client())
    assert result.complete and result.usage.total_tokens == 3
    assert fact.relationships[0].relation_type == '前夫妻'
    assert fact.semantic_reviews is None


@pytest.mark.asyncio
async def test_honorific_and_one_message_do_not_establish_a_servant_or_employment_contract():
    body = '林悦说：“大小姐请你过去。”'
    fact = ChapterFact(novel_id='qa',chapter_id=1,source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        relationships=[{'person_a':'苏宁','person_b':'林悦','relation_type':'主仆','evidence':body}])

    class Client:
        async def generate(self, **kwargs):
            assert '一次传话' in kwargs['system'] and '主仆/雇佣/上下级' in kwargs['system']
            claims=json.loads(kwargs['prompt'])['claims']
            return {'decisions':[{'id':c['id'],'verdict':'uncertain','reason':'称呼和传话不确立工作关系',
                'support_line':1,'category':'other'}for c in claims]},LlmUsage()

    await review_source_support(fact,body,Client())
    assert review_complete(fact)
    assert project_semantic_fact(fact).relationships == []


@pytest.mark.asyncio
async def test_incomplete_relation_proposal_preserves_the_paid_original():
    from src.extraction.relationship_review import review_relationship_facts
    fact = ChapterFact(novel_id='qa', chapter_id=1, relationships=[{
        'person_a':'宁安','person_b':'林悦','relation_type':'夫妻'}])
    before = fact.model_dump()

    class Client:
        async def generate(self, **kwargs):
            return {'decisions':[]}, LlmUsage(1,1,2)

    result = await review_relationship_facts(fact, '两人已离婚。', Client())
    assert not result.complete and result.usage.total_tokens == 4
    assert fact.model_dump() == before


@pytest.mark.parametrize('relation,quote', [
    ('前夫妻', '林悦是宁安的前妻。'),
    ('夫妻', '宁安与前妻林悦已经再次登记结婚。'),
    ('夫妻', '宁安向林悦讲述前妻苏姐的事。'),
])
def test_former_mention_does_not_blanket_reject_valid_relation(relation, quote):
    from src.extraction.semantic_review import _former_partner_quote_cannot_prove_current_relation
    assert not _former_partner_quote_cannot_prove_current_relation('宁安','林悦',relation,quote)
@pytest.mark.asyncio
async def test_rejected_relationship_can_keep_a_valid_counter_source_line():
    from src.extraction.relationship_review import review_relationship_facts
    body = "宁安宣布解除与林悦的婚约。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, relationships=[{
        "person_a": "宁安", "person_b": "林悦", "relation_type": "婚约", "is_new": True}])

    class Client:
        async def generate(self, **kwargs):
            return {"decisions": [{"index": 0, "relation_type": None, "source_line": 1,
                "reason": "原文明确已经解除，不保留当前婚约"}]}, LlmUsage()

    result = await review_relationship_facts(fact, body, Client())
    assert result.complete
    assert fact.relationships == []
