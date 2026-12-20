import pytest
from src.extraction.scene_context_review import review_scene_contexts
from src.infra.llm_client import LlmUsage,LLMOutputTruncatedError
from src.models.chapter_fact import ChapterFact


@pytest.mark.asyncio
async def test_truncated_repetitive_scene_response_has_one_source_bound_repair():
    body="她站在院子里。院子里下着雨。"
    class Reader:
        calls=0
        async def generate(self,**kwargs):
            self.calls+=1
            if self.calls==1:
                error=LLMOutputTruncatedError('scene repeated until output length')
                error.usage=LlmUsage(4,5,9)
                raise error
            assert '重复' in kwargs['prompt']
            return {'scene_contexts':[{'scene_id':0,'narrative_frame':'current','time_basis':'none','time':'','time_evidence_line':None,
                'location':'院子','location_evidence_line':1,'environment':'下着雨','environment_evidence_line':2}],
                'source_ranges':[{'start_line':1,'end_line':2,'scene_id':0,'narrative_frame':'current'}]},LlmUsage(2,3,5)
    reader=Reader();fact=ChapterFact(novel_id='qa',chapter_id=1)
    result=await review_scene_contexts(fact,body,reader)
    assert result.complete and reader.calls==2 and result.usage.total_tokens==14
    assert result.candidate_scenes[-1].environment=='下着雨'
    assert fact.scene_contexts is None


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_cap", [8192, 16384])
async def test_scene_output_length_repair_uses_available_capacity_without_exceeding_endpoint(provider_cap):
    body = "她站在院子里。院子里下着雨。"

    class Reader:
        max_output_tokens = provider_cap
        calls = []

        async def generate(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                error = LLMOutputTruncatedError("actual scene JSON exhausted its visible output budget")
                error.usage = LlmUsage(1, 2, 3)
                raise error
            assert kwargs["max_tokens"] == provider_cap
            return {"scene_contexts": [], "source_ranges": [{"start_line": 1, "end_line": 2,
                "scene_id": None, "narrative_frame": "current"}]}, LlmUsage(1, 2, 3)

    reader = Reader()
    result = await review_scene_contexts(ChapterFact(novel_id="qa", chapter_id=1), body, reader)
    assert result.complete and len(reader.calls) == 2
    assert reader.calls[0]["max_tokens"] == 8192
    assert result.usage.total_tokens == 6
