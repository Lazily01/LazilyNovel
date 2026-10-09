"""Observing summaries cannot be attributed to the depicted figure."""
import hashlib
import json

import pytest

from src.extraction.event_review import review_event_facts
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ChapterFact


@pytest.mark.asyncio
async def test_observed_content_must_not_keep_observers_action_summary():
    body = "宁安看到林悦照片的嘴角变了。"
    fact = ChapterFact(novel_id="qa",chapter_id=1,source_digest=hashlib.sha256(body.encode()).hexdigest(),
        characters=[{"name":"宁安"},{"name":"林悦"}], events=[{"summary":body,"type":"其他"}])
    before = fact.model_dump()

    class WrongActor:
        calls = 0

        async def generate(self, **kwargs):
            self.calls += 1
            return {"decisions":[{"index":0,"reason":"只给错误演员的复现",
                "events":[{"summary":"宁安看到林悦照片的嘴角变了","evidence":body,"evidence_line":1,
                    "actor":"林悦","participants":["宁安","林悦"],"location":None,
                    "narrative_frame":"current","assertion_layer":"observed_action","perspective_actor":"宁安"}]}]},LlmUsage(1,1,2)

    reader = WrongActor()
    result = await review_event_facts(fact,body,reader)
    assert not result.complete
    assert fact.model_dump() == before
    assert reader.calls == 2
