"""Literary uncertainty cannot promote wrong age/duration or epistemic facts."""
import hashlib
import json

import pytest

from src.extraction.semantic_review import review_source_support, review_complete, project_semantic_fact
from src.models.chapter_fact import ChapterFact
from src.infra.llm_client import LlmUsage


@pytest.mark.asyncio
@pytest.mark.parametrize("body,claim,verdict", [
    ("妹妹十三岁溺亡，二十二年前发生。", "妹妹十三年前溺亡，来历未解", "rejected"),
    ("妹妹十三岁溺亡，二十二年前发生。", "妹妹十三岁溺亡，二十二年前的旧事尚未解释", "supported"),
    ("甲猜乙不知道账本。", "乙不知道账本，账本的来历未解", "rejected"),
    ("甲猜乙不知道账本。", "甲猜乙不知道账本，账本的来历未解", "supported"),
])
async def test_premise_check_never_rewrites_a_wrong_claim_into_a_supported_one(body,claim,verdict):
    fact=ChapterFact(novel_id="qa",chapter_id=1,source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        foreshadowing=[{"name":"旧事","content":claim,"seed_evidence":body}])

    class Reviewer:
        async def generate(self,**kwargs):
            payload=json.loads(kwargs["prompt"])
            if "premises" in kwargs["format"]["properties"]:
                return {"premises":[{"id":c["id"],"verdict":verdict,"reason":"完整数值和归属核对",
                    "source_lines":[1],"assertions":[{"candidate_span":c["claim"],"basis":"narrated_fact","source_line":1}]}
                    for c in payload["claims"]]},LlmUsage(4,2,6)
            return {"decisions":[{"id":c["id"],"verdict":"supported","reason":"故意模拟只检查谜题的大批审核",
                "support_line":1,"category":"other"}for c in payload["claims"]]},LlmUsage(3,1,4)

    usage=await review_source_support(fact,body,Reviewer())
    assert review_complete(fact) and usage.total_tokens==10
    assert bool(project_semantic_fact(fact).foreshadowing)==(verdict=="supported")
    assert fact.foreshadowing[0].content==claim


@pytest.mark.asyncio
async def test_model_supported_verdict_cannot_promote_age_into_elapsed_years():
    body="妹妹十三岁溺亡，二十二年前发生。"
    claim="妹妹十三年前溺亡，来历未解"
    fact=ChapterFact(novel_id="qa",chapter_id=1,source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        foreshadowing=[{"name":"旧事","content":claim,"seed_evidence":body}])
    class MistakenModel:
        async def generate(self,**kwargs):
            rows=json.loads(kwargs["prompt"])["claims"]
            if "premises"in kwargs["format"]["properties"]:
                return {"premises":[{"id":c["id"],"verdict":"supported","reason":"故意模拟年龄被读错",
                    "source_lines":[1],"assertions":[{"candidate_span":c["claim"],"basis":"narrated_fact","source_line":1}]}for c in rows]},LlmUsage()
            return {"decisions":[{"id":c["id"],"verdict":"supported","reason":"错误支持","support_line":1,"category":"other"}for c in rows]},LlmUsage()
    await review_source_support(fact,body,MistakenModel())
    assert review_complete(fact)
    assert fact.semantic_reviews[0].verdict=="rejected"
    assert project_semantic_fact(fact).foreshadowing==[]


@pytest.mark.asyncio
async def test_source_quote_in_candidate_slot_has_one_paid_protocol_repair():
    body="原文说旧门在院子里。"
    claim="旧门来历未知"
    fact=ChapterFact(novel_id="qa",chapter_id=1,source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),foreshadowing=[{"name":"旧门","content":claim,"seed_evidence":body}])
    class Repair:
        calls=0
        async def generate(self,**kwargs):
            data=json.loads(kwargs["prompt"])
            if "premises"in kwargs["format"]["properties"]:
                self.calls+=1
                if self.calls==2:assert data["protocol_errors"]["span_mismatches"]
                return {"premises":[{"id":c["id"],"verdict":"supported","reason":"有据",
                    "source_lines":[1],"assertions":[{"candidate_span":body if self.calls==1 else claim,"basis":"question","source_line":1}]}for c in data["claims"]]},LlmUsage(1,1,2)
            return {"decisions":[{"id":c["id"],"verdict":"supported","reason":"有据","support_line":1,"category":"other"}for c in data["claims"]]},LlmUsage(1,1,2)
    reviewer=Repair()
    usage=await review_source_support(fact,body,reviewer)
    assert review_complete(fact) and reviewer.calls==2 and usage.total_tokens==6


@pytest.mark.asyncio
async def test_fragment_selection_cannot_skip_an_unsupported_premise():
    body = '照片放在桌上。'
    claim = '照片放在桌上，照片里的人已确认是宁安'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        foreshadowing=[{'name': '照片', 'content': claim, 'seed_evidence': body}])

    class Client:
        async def generate(self, **kwargs):
            data = json.loads(kwargs['prompt'])
            if 'premises' in kwargs['format']['properties']:
                return {'premises': [{'id': c['id'], 'verdict': 'supported', 'reason': '只核桌上照片',
                    'source_lines': [1], 'assertions': [{'candidate_span': '照片放在桌上',
                        'basis': 'narrated_fact', 'source_line': 1}]} for c in data['claims']]}, LlmUsage()
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '过宽夹具',
                'support_line': 1, 'category': 'other'} for c in data['claims']]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert not review_complete(fact)
    assert project_semantic_fact(fact).foreshadowing == []


@pytest.mark.asyncio
async def test_missing_claim_parts_use_the_existing_single_protocol_repair():
    body = '院门换了锁，谁换的还不知道。'
    claim = '院门换了锁，谁换的还不知道'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        foreshadowing=[{'name': '院门', 'content': claim, 'seed_evidence': body}])

    class Client:
        calls = 0
        async def generate(self, **kwargs):
            data = json.loads(kwargs['prompt'])
            if 'premises' in kwargs['format']['properties']:
                self.calls += 1
                if self.calls == 2:
                    assert data['protocol_errors']['missing_candidate_parts']
                return {'premises': [{'id': c['id'], 'verdict': 'supported', 'reason': '事件明确，责任人待查',
                    'source_lines': [1], 'assertions': [{'candidate_span': '院门换了锁' if self.calls == 1 else claim,
                        'basis': 'question', 'source_line': 1}]} for c in data['claims']]}, LlmUsage(1,1,2)
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '直接来源',
                'support_line': 1, 'category': 'other'} for c in data['claims']]}, LlmUsage(1,1,2)

    client = Client()
    usage = await review_source_support(fact, body, client)
    assert client.calls == 2 and usage.total_tokens == 6
    assert review_complete(fact)


@pytest.mark.asyncio
@pytest.mark.parametrize("body,claim,line,expected", [
    ('“你为商会办事？”\n那人没有回答。', '那人为商会办事，身份尚未明', 1, False),
    ('“你为商会办事？”\n那人说：“是，我为商会办事。”', '那人声称为商会办事，身份尚未明', 2, True),
    ('“你为商会办事？”\n那人没有回答。', '他问那人是否为商会办事，尚未得到回答', 1, True),
    ('那人是商会的雇员。', '那人为商会办事，身份尚未明', 1, True),
    ('“你为商会办事？”那人回答：“对。”', '那人声称为商会办事，身份尚未明', 1, True),
    ('“你为商会办事？”\n那人没有回答。', '那人为商会办事，是谁让他来还不知道', 1, False),
    ('“你为商会办事？”\n那人没有回答。', '那人为商会办事，是否他自己要来尚未回答', 1, False),
])
async def test_pure_source_question_cannot_confirm_an_affirmative_clue_premise(body, claim, line, expected):
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        foreshadowing=[{'name': '来客', 'content': claim, 'seed_evidence': body.splitlines()[0]}])

    class Model:
        async def generate(self, **kwargs):
            rows = json.loads(kwargs['prompt'])['claims']
            if 'premises' in kwargs['format']['properties']:
                return {'premises': [{'id': c['id'], 'verdict': 'supported', 'reason': '模拟把问句误作肯定',
                    'source_lines': [line], 'assertions': [{'candidate_span': c['claim'],
                        'basis': 'narrated_fact' if body == '那人是商会的雇员。' else 'character_claim',
                        'source_line': line}]} for c in rows]}, LlmUsage()
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '原始宽泛通过',
                'support_line': line, 'category': 'other'} for c in rows]}, LlmUsage()

    await review_source_support(fact, body, Model())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).foreshadowing) == expected
    assert fact.foreshadowing[0].content == claim


@pytest.mark.asyncio
@pytest.mark.parametrize("attributed,narrated", [(False, False), (True, False), (False, True)])
async def test_character_claim_premise_needs_attribution_not_source_name_in_later_suffix(attributed, narrated):
    body = "帽子人不是东楼的人，他的身份未知。" if narrated else "周航说：“帽子人不是东楼的人，我也查不到底。”"
    claim = ("据周航说，" if attributed else "") + "帽子人不是东楼的人，连周航都查不到底，身份未知"
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        foreshadowing=[{"name": "帽子人", "content": claim, "seed_evidence": body}])

    class Verifier:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            if "premises" in kwargs["format"]["properties"]:
                return {"premises": [{"id": c["id"], "verdict": "supported", "reason": "模拟源有台词却不核候选归责",
                    "source_lines": [1], "assertions": [{"candidate_span": c["claim"],
                        "basis": "narrated_fact" if narrated else "character_claim", "source_line": 1}]} for c in claims]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "other", "reason": "源断言存在"} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).foreshadowing) == (attributed or narrated)
    assert fact.foreshadowing[0].content == claim


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["他自称", "据传闻", "疑似", "可能", "或许"])
async def test_uncertain_or_self_claimed_premise_remains_qualified(prefix):
    body = ("帽子人说：“我是东楼派来的。”" if prefix == "他自称" else
        "传闻说帽子人是东楼派来的。" if prefix == "据传闻" else "周航说：“我怀疑帽子人是东楼派来的。”")
    claim = prefix + "是东楼派来的，来意不明"
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        foreshadowing=[{"name": "来意", "content": claim, "seed_evidence": body}])

    class Verifier:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            if "premises" in kwargs["format"]["properties"]:
                return {"premises": [{"id": c["id"], "verdict": "supported", "reason": "限定来源/可能性已保留",
                    "source_lines": [1], "assertions": [{"candidate_span": c["claim"], "basis": "thought", "source_line": 1}]}
                    for c in claims]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "other", "reason": "本测试假源与候选限定均支持"} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).foreshadowing
