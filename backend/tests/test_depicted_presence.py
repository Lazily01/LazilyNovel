import hashlib
import json

import pytest
from src.models.chapter_fact import ChapterFact
from src.extraction.semantic_review import review_source_support,project_semantic_fact,review_complete
from src.infra.llm_client import LlmUsage


@pytest.mark.asyncio
async def test_visible_someones_shadow_is_not_visible_person_body():
    body="灯下林娜的倒影站在水面。影子伸手接走照片。"
    fact=ChapterFact(novel_id="qa",chapter_id=1,source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),present_characters=["林娜","影子"],
        characters=[{"name":"林娜","presence_frame":"current","presence_evidence":body.split('。')[0]+'。'}],
        local_participants=[{"name":"影子","presence_frame":"current","presence_evidence":body.split('。')[1]+'。'}])
    class Reviewer:
        async def generate(self,**kwargs):
            if "presence_contexts" in kwargs["format"]["properties"]:
                return {"presence_contexts": [{"id": q["id"],
                    "context": "mentioned_only" if q["reference"] == "林娜" else "current_entity",
                    "source_line": 1 if q["reference"] == "林娜" else 2,
                    "reason": "被映本人不在场，独立影子有当前取物动作"}
                    for q in json.loads(kwargs['prompt'])['queries']]}, LlmUsage()
            claims=json.loads(kwargs['prompt'])['claims']
            return {'decisions':[{'id':c['id'],'verdict':'supported','reason':'故意只因看见影子认为见到本体',
                'support_line':1 if c['subject']=='林娜'else 2,'category':'other'}for c in claims]},LlmUsage()
    await review_source_support(fact,body,Reviewer())
    assert review_complete(fact)
    projected=project_semantic_fact(fact)
    assert projected.present_characters==['影子']
    assert projected.local_participants[0].name=='影子'
