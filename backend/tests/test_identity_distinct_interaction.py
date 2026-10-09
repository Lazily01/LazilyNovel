import pytest
from src.extraction.semantic_review import review_identity_links
from src.infra.llm_client import LlmUsage


@pytest.mark.asyncio
async def test_alias_continuity_does_not_certify_equality_to_the_other_endpoint():
    body="老太太的眼神聚到了林渊脸上。林渊给老太太治疗。"
    links=[{'id':0,'canonical_name':'林渊','canonical_reference':'林渊','alias_reference':'老太太',
        'evidence':[body.split('。')[0]+'。']}]
    class Wrong:
        async def generate(self,**kwargs):
            import json
            claims=json.loads(kwargs['prompt'])['claims']
            return {'decisions':[{'id':c['id'],'verdict':'supported','reason':'老太太引用前后一致，与林渊同场',
                'support_line':1,'category':'established_reference','same_entity':True}for c in claims]},LlmUsage()
    result=await review_identity_links(body,Wrong(),links,novel_id='qa',chapter_id=1)
    assert result.complete and result.supported_link_ids==[]
