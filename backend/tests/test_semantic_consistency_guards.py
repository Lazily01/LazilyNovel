"""Structured assertions are verified in full, never patched into other claims."""
import hashlib
import json

import pytest

from src.extraction.semantic_review import review_source_support, project_semantic_fact, review_complete
from src.models.chapter_fact import ChapterFact
from src.infra.llm_client import LlmUsage


@pytest.mark.asyncio
@pytest.mark.parametrize("field,kind,claim,quote,required", [
    ("events", "event", {"summary":"甲看见店灯", "type":"其他", "location":"饭店",
        "evidence":"甲在河边看见饭店的灯。", "narrative_frame":"current"},
        "甲在河边看见饭店的灯。", "真实身处"),
    ("spatial_relationships", "spatial", {"source":"房间", "target":"住宅",
        "relation_type":"contains", "value":"住宅包含房间"}, "住宅包含房间。", "source包含target"),
    ("item_events", "item", {"item_name":"盒子", "item_type":"容器", "action":"获得", "actor":"甲"},
        "甲拉开抽屉看见盒子。", "取得"),
    ("locations", "place_profile", {"name":"邮局", "type":"设施", "role":"setting"},
        "甲在书店门前，乙提到了邮局。", "范围端点"),
    ("foreshadowing", "foreshadowing", {"name":"图中本人", "content":"照片中的人就是甲，身份未解",
        "status":"pending", "seed_evidence":"图中人有着与甲相同的脸。"},
        "图中人有着与甲相同的脸。", "reason"),
])
async def test_each_domain_checks_its_entire_assertion_without_rewriting(field, kind, claim, quote, required):
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(quote.encode()).hexdigest(), **{field:[claim]})
    before = getattr(fact, field)[0].model_dump()

    class Reviewer:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            assert {c["kind"] for c in payload["claims"]} == {kind}
            assert required in kwargs["system"]
            return {"decisions":[{"id":c["id"], "verdict":"rejected",
                "reason":"无据核心字段", "support_line":1,
                "category":"other"} for c in payload["claims"]]}, LlmUsage(2,1,3)

    await review_source_support(fact, quote, Reviewer())
    assert review_complete(fact)
    assert getattr(fact, field)[0].model_dump() == before
    assert getattr(project_semantic_fact(fact), field) == []
