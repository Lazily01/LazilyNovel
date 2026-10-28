import hashlib
import json

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from src.models.chapter_fact import ChapterFact
from src.infra.llm_client import LLMOutputTruncatedError, LlmUsage
from src.extraction import semantic_review as semantic_module
from src.extraction.semantic_review import (
    collect_claims, review_source_support, review_complete, project_semantic_fact,
)


def fact_for(body):
    return ChapterFact(novel_id="qa", chapter_id=3,
        source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        present_characters=["宁安"], characters=[{
            "name": "宁安", "appearance": "仍坐在椅子上", "appearance_evidence": "宁安坐在椅子上。",
            "appearance_frame": "current", "emotions": [], "attitudes": [],
        }], scene_contexts=[{
            "narrative_frame": "current", "environment": "宁安穿着灰色外套",
            "environment_evidence": "宁安穿着灰色外套。",
        }])


class Reviewer:
    max_output_tokens = 16384

    async def generate(self, **kwargs):
        payload = json.loads(kwargs["prompt"])
        if "presence_contexts" in kwargs["format"]["properties"]:
            return {"presence_contexts": [{"id": q["id"], "context": "current_entity", "source_line": 1,
                "reason": "实际现场人物"} for q in payload["queries"]]}, LlmUsage()
        claims = payload["claims"]
        self.claims = claims
        return {"decisions": [{"id": c["id"],
            "verdict": "supported" if c["kind"] == "presence" else "rejected",
            "reason": "人物动作不属于环境，后文已经站起离开", "support_line": 1 if c["kind"] == "presence" else None,
        } for c in claims], "additional_present": []}, LlmUsage(10, 5, 15)


@pytest.mark.asyncio
async def test_pending_clue_review_checks_end_of_chapter_not_only_early_seed():
    body = "宁安担心到不了北城。\n当天傍晚，他抵达北城。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        foreshadowing=[{"name": "能否到北城", "content": "宁安能否到北城尚未可知", "status": "pending",
            "seed_evidence": body.splitlines()[0]}])

    class Client:
        async def generate(self, **kwargs):
            assert "早先埋设有据不证明章末仍pending" in kwargs["system"]
            return {"decisions": [{"id": c["id"], "verdict": "rejected", "reason": "后文明说已抵达",
                "support_line": 2, "category": "other"} for c in json.loads(kwargs["prompt"])["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert review_complete(fact)
    assert project_semantic_fact(fact).foreshadowing == []


@pytest.mark.asyncio
async def test_concept_review_distinguishes_a_speaker_claim_from_world_mechanism():
    body = '宁安说：“只要喝水就能治愈所有伤。”\n林悦并未尝试，也没有人证实这说法。'
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        new_concepts=[{"name": "喝水疗伤", "category": "机制", "definition": "喝水可以治愈所有伤"}])

    class Client:
        async def generate(self, **kwargs):
            assert "台词中说过不等于机制成立" in kwargs["system"]
            return {"decisions": [{"id": c["id"], "verdict": "rejected", "reason": "仅有角色声称",
                "support_line": 1, "category": "other"} for c in json.loads(kwargs["prompt"])["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert review_complete(fact)
    assert project_semantic_fact(fact).new_concepts == []


@pytest.mark.asyncio
@pytest.mark.parametrize('category,expected', [('ambient', '影子捞起照片。'), ('character_action', ''), ('mixed', '')])
async def test_environment_requires_ambient_classification_even_if_the_quote_is_real(category, expected):
    body = '影子捞起照片。'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        scene_contexts=[{'narrative_frame': 'current', 'environment': body, 'environment_evidence': body}])

    class Client:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'reason': '分类夹具',
                'support_line': 1, 'category': category if c['kind'] == 'environment' else 'other'}
                for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert project_semantic_fact(fact).scene_contexts[0].environment == expected
    assert fact.scene_contexts[0].environment == body

@pytest.mark.asyncio
async def test_echoing_claims_is_retried_with_concrete_decision_field_errors():
    body = "宁安站在门口。"
    fact = ChapterFact(novel_id="qa",chapter_id=1,source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),present_characters=["宁安"],
        characters=[{"name":"宁安","presence_frame":"current","presence_evidence":body}])

    class EchoThenReview:
        calls = 0

        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "presence_contexts" in kwargs["format"]["properties"]:
                return {"presence_contexts": [{"id": q["id"], "context": "current_entity", "source_line": 1,
                    "reason": "当前站在门口"} for q in payload["queries"]]}, LlmUsage()
            self.calls += 1
            if self.calls == 1:
                return {"decisions":payload["claims"]},LlmUsage(3,2,5)
            assert payload["protocol_errors"]["malformed_decision_ids"]
            return {"decisions":[{"id":c["id"],"verdict":"supported","reason":"原文当前站在门口",
                "support_line":1,"category":"other"}for c in payload["claims"]]},LlmUsage(4,1,5)

    reviewer=EchoThenReview()
    usage=await review_source_support(fact,body,reviewer)
    assert reviewer.calls == 2 and usage.total_tokens == 10
    assert review_complete(fact)


@pytest.mark.asyncio
async def test_real_quote_does_not_make_wrong_scene_category_or_earlier_state_trusted():
    body = "宁安坐在椅子上。\n宁安穿着灰色外套。\n后来宁安站起来离开了。"
    fact = fact_for(body)
    await review_source_support(fact, body, Reviewer())
    assert review_complete(fact)
    projected = project_semantic_fact(fact)
    assert projected.characters[0].appearance is None
    assert projected.scene_contexts == []
    assert projected.present_characters == ["宁安"]
    assert fact.characters[0].appearance == "仍坐在椅子上"
    assert fact.scene_contexts[0].environment == "宁安穿着灰色外套"


@pytest.mark.asyncio
@pytest.mark.parametrize("reduced_supported", [False, True])
async def test_rejected_scene_can_keep_proven_last_place_only_after_reduced_combination_review(reduced_supported):
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
    body = "天刚亮，沈宁到了书房。\n离开后，她回到出租屋楼下。"
    fact = ChapterFact(novel_id="qa", chapter_id=2, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True, source_digest=hashlib.sha256(body.encode()).hexdigest(),
        scene_contexts=[{"narrative_frame": "current", "time": "天刚亮", "time_evidence": body.splitlines()[0],
                         "location": "出租屋楼下", "location_evidence": body.splitlines()[1]}])

    class Client:
        calls = 0

        async def generate(self, **kwargs):
            if "place_contexts" in kwargs["format"]["properties"]:
                return {"place_contexts": [{"id": q["id"], "basis": "actual_position", "source_line": 2,
                    "reason": "源回到出租屋楼下，只配位置"} for q in json.loads(kwargs["prompt"])["queries"]]}, LlmUsage()
            self.calls += 1
            claims = json.loads(kwargs["prompt"])["claims"]
            if self.calls > 1:
                scene_claims = [c for c in claims if c["kind"] == "scene"]
                assert any(json.loads(c["claim"]) == {"time": "", "location": "出租屋楼下", "environment": ""} for c in scene_claims)
                assert json.loads(kwargs["prompt"])["scene_projection_context"]["original_snapshot"]["time"] == "天刚亮"
            values = []
            for c in claims:
                if self.calls == 1:
                    verdict = "rejected" if c["kind"] == "scene" else "supported"
                elif c["kind"] == "scene":
                    subset = json.loads(c["claim"])
                    verdict = "supported" if reduced_supported and subset["location"] and not subset["time"] else "rejected"
                else:
                    verdict = "supported"
                values.append({"id": c["id"], "verdict": verdict, "reason": "早钟点不属于后场；缩减组合独审", "support_line": 1 if c["kind"] == "time" else 2,
                    "category": "current_time" if c["kind"] == "time" else "other"})
            return {"decisions": values}, LlmUsage()

    client = Client()
    await review_source_support(fact, body, client)
    assert review_complete(fact) and client.calls == 2
    scenes = project_semantic_fact(fact).scene_contexts
    if reduced_supported:
        assert len(scenes) == 1 and scenes[0].location == "出租屋楼下" and scenes[0].time == ""
        twice = project_semantic_fact(project_semantic_fact(fact))
        assert twice.scene_contexts[0].location == "出租屋楼下"
    else:
        assert scenes == []
    assert fact.scene_contexts[0].time == "天刚亮"  # Paid original is retained.
    if reduced_supported:
        changed = fact.model_copy(deep=True)
        changed.scene_contexts[0].time = "中午"
        assert project_semantic_fact(changed).scene_contexts == []  # Proof is bound to the original group.


@pytest.mark.asyncio
async def test_optional_reduced_scene_failure_keeps_completed_base_review_conservative():
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, is_reviewed_projection
    body = "天刚亮，她在书房。\n后来她到了楼下。"
    fact = ChapterFact(novel_id="qa", chapter_id=2, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True, source_digest=hashlib.sha256(body.encode()).hexdigest(),
        scene_contexts=[{"narrative_frame": "current", "time": "天刚亮", "time_evidence": body.splitlines()[0],
                         "location": "楼下", "location_evidence": body.splitlines()[1]}])

    class Client:
        calls = 0

        async def generate(self, **kwargs):
            if "place_contexts" in kwargs["format"]["properties"]:
                return {"place_contexts": [{"id": q["id"], "basis": "actual_position", "source_line": 2,
                    "reason": "基本位置仍有源，断连只针对optional组合"} for q in json.loads(kwargs["prompt"])["queries"]]}, LlmUsage()
            self.calls += 1
            if self.calls > 1:
                raise RuntimeError("optional reduced scene review disconnected")
            claims = json.loads(kwargs["prompt"])["claims"]
            return {"decisions": [{"id": c["id"], "verdict": "rejected" if c["kind"] == "scene" else "supported",
                "reason": "原组不兼容", "support_line": 1 if c["kind"] == "time" else 2,
                "category": "current_time" if c["kind"] == "time" else "other"} for c in claims]}, LlmUsage()

    client = Client()
    await review_source_support(fact, body, client)
    assert client.calls == 2 and review_complete(fact)
    projected = project_semantic_fact(fact)
    assert is_reviewed_projection(projected) and projected.scene_contexts == []
    next(r for r in fact.semantic_reviews if r.kind == "location").verdict = "not_reviewed"
    assert not review_complete(fact) and not is_reviewed_projection(fact)


@pytest.mark.asyncio
async def test_unknown_ids_duplicate_verdicts_and_missing_support_cannot_mark_complete():
    body = "宁安坐在椅子上。\n宁安穿着灰色外套。"
    fact = fact_for(body)

    class BadReviewer:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            cid = claims[0]["id"]
            return {"decisions": [
                {"id": cid, "verdict": "supported", "reason": "通过", "support_line": 1},
                {"id": cid, "verdict": "rejected", "reason": "冲突", "support_line": None},
                {"id": "unknown", "verdict": "supported", "reason": "造ID", "support_line": 1},
            ], "additional_present": []}, LlmUsage()

    await review_source_support(fact, body, BadReviewer())
    assert not review_complete(fact)
    assert all(review.verdict == "not_reviewed" for review in fact.semantic_reviews)
    assert project_semantic_fact(fact).scene_contexts == []


@pytest.mark.asyncio
async def test_review_disconnect_preserves_paid_fact_and_failed_response_usage():
    body = "宁安坐在椅子上。"
    fact = fact_for(body)

    class BrokenReviewer:
        async def generate(self, **kwargs):
            error = RuntimeError("transport interrupted")
            error.usage = LlmUsage(8, 2, 10)
            raise error

    usage = await review_source_support(fact, body, BrokenReviewer())
    assert usage.total_tokens == 10
    assert fact.characters[0].appearance == "仍坐在椅子上"
    assert fact.semantic_reviews is None and not review_complete(fact)
    assert project_semantic_fact(fact).characters[0].appearance is None


def test_changed_claim_is_not_covered_by_an_old_support_verdict():
    body = "宁安坐在椅子上。"
    fact = fact_for(body)
    original = collect_claims(fact)
    fact.characters[0].appearance = "宁安早已死亡"
    changed = collect_claims(fact)
    assert {c["id"] for c in changed if c["kind"] == "state"} != {c["id"] for c in original if c["kind"] == "state"}


def test_primary_generation_schema_does_not_accept_self_reported_verification():
    from src.extraction.chapter_fact_extractor.schema import _build_extraction_schema
    schema = _build_extraction_schema()
    assert "semantic_reviews" not in schema["properties"]
    assert "source_review_complete" not in schema["properties"]
    assert "source_review_signature" not in schema["properties"]
    assert "presence_evidence" not in schema["$defs"]["CharacterFact"]["properties"]
    assert "presence_frame" not in schema["$defs"]["CharacterFact"]["properties"]
    assert "memory_contract_version" not in schema["properties"]
    assert "FactSemanticReview" not in schema["$defs"]


@pytest.mark.asyncio
async def test_support_verifier_does_not_reintroduce_mentioned_people_as_present():
    body = "宁安坐在椅子上。\n宁安穿着灰色外套。\n他想起姐姐过去常对弟弟说话。"
    fact = fact_for(body)

    class ExtraPeople(Reviewer):
        async def generate(self, **kwargs):
            result, usage = await super().generate(**kwargs)
            result["additional_present"] = [{"name": "姐姐", "evidence_line": 3}]
            return result, usage

    await review_source_support(fact, body, ExtraPeople())
    assert fact.present_characters == ["宁安"]
    assert [character.name for character in fact.characters] == ["宁安"]


@pytest.mark.asyncio
async def test_mixed_state_can_keep_verbatim_persistent_injury_without_pinning_old_position():
    body = "王姨额头的纱布仍渗着血。\n王姨坐到桌边吃面。"
    fact = ChapterFact(novel_id="qa", chapter_id=3, source_review_complete=True, present_characters=["王姨"], characters=[{
        "name": "王姨", "appearance": "额头纱布渗血，仍站在门口", "appearance_frame": "current",
        "appearance_evidence": "王姨额头的纱布仍渗着血。", "emotions": [], "attitudes": []}])

    class SplitReviewer:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "presence_contexts" in kwargs["format"]["properties"]:
                return {"presence_contexts": [{"id": q["id"], "context": "current_entity", "source_line": 1,
                    "reason": "现场持续伤势人物"} for q in payload["queries"]]}, LlmUsage()
            claims = payload["claims"]
            if 'states' in kwargs['format']['properties']:
                return {'states': [{'id': c['id'], 'category': 'persistent_state', 'reason': '独立确认持续伤势'}
                    for c in claims]}, LlmUsage()
            decisions = []
            for claim in claims:
                if claim['kind'] == 'state' and claim['claim'] == '王姨额头的纱布仍渗着血':
                    decisions.append({'id': claim['id'], 'verdict': 'supported', 'reason': '替代候选另行核对，伤势仍明确',
                        'support_line': 1, 'category': 'persistent_state'})
                    continue
                decisions.append({"id": claim["id"], "verdict": "rejected" if claim["kind"] == "state" else "supported",
                    "reason": "后文位置改变，但伤势仍直接明确", "support_line": 1, "category": "temporary_action",
                    "counter_line": 2 if claim["kind"] == "state" else None,
                    "replacement_claim": "王姨额头的纱布仍渗着血" if claim["kind"] == "state" else None,
                    "replacement_line": 1 if claim["kind"] == "state" else None,
                    "replacement_category": "persistent_state" if claim["kind"] == "state" else None})
            return {"decisions": decisions}, LlmUsage()

    await review_source_support(fact, body, SplitReviewer())
    projected = project_semantic_fact(fact)
    assert projected.characters[0].appearance == "王姨额头的纱布仍渗着血"
    assert "门口" not in projected.characters[0].appearance
    assert fact.characters[0].appearance == "额头纱布渗血，仍站在门口"
    assert review_complete(projected)
    assert project_semantic_fact(projected).characters[0].appearance == projected.characters[0].appearance


@pytest.mark.asyncio
async def test_invented_replacement_cannot_turn_a_rejected_claim_into_supported_state():
    body = "宁安坐在椅子上。"
    fact = fact_for(body)

    class Invented(Reviewer):
        async def generate(self, **kwargs):
            result, usage = await super().generate(**kwargs)
            if "presence_contexts" in result:
                return result, usage
            for decision in result["decisions"]:
                decision.update(replacement_claim="宁安已经痊愈", replacement_line=1, replacement_category="persistent_state")
            return result, usage

    await review_source_support(fact, body, Invented())
    assert project_semantic_fact(fact).characters[0].appearance is None
    assert not any(review.replacement_claim for review in fact.semantic_reviews)


@pytest.mark.asyncio
async def test_small_state_check_rejects_completed_interaction_and_records_both_call_costs():
    body = "宁安借给林悦十元钱。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_review_complete=True, characters=[{
        "name": "宁安", "appearance": "借给林悦十元钱", "appearance_evidence": body,
        "appearance_frame": "current", "emotions": [], "attitudes": [],
    }])

    class IndependentCategory:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            if "states" in kwargs["format"]["properties"]:
                return {"states": [{"id": claim["id"], "category": "action", "reason": "这是一次交钱动作"} for claim in claims]}, LlmUsage(2, 3, 5)
            return {"decisions": [{"id": claim["id"], "verdict": "supported", "reason": "原句有此事",
                "category": "persistent_state", "support_line": 1} for claim in claims]}, LlmUsage(4, 6, 10)

    usage = await review_source_support(fact, body, IndependentCategory())
    assert usage.total_tokens == 15
    assert review_complete(fact)
    assert project_semantic_fact(fact).characters[0].appearance is None
    assert fact.characters[0].appearance == "借给林悦十元钱"


@pytest.mark.asyncio
async def test_missing_independent_state_confirmation_is_retryable_and_not_accepted():
    body = "宁安仍然住院。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[{
        "name": "宁安", "appearance": "仍然住院", "appearance_evidence": body, "appearance_frame": "current",
    }])

    class MissingCategory:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            if "states" in kwargs["format"]["properties"]:
                return {"states": []}, LlmUsage()
            return {"decisions": [{"id": claim["id"], "verdict": "supported", "reason": "原句支持",
                "category": "persistent_state", "support_line": 1} for claim in claims]}, LlmUsage()

    await review_source_support(fact, body, MissingCategory())
    assert not review_complete(fact)
    assert project_semantic_fact(fact).characters[0].appearance is None


@pytest.mark.asyncio
@pytest.mark.parametrize("confirmed", [False, True])
async def test_image_identity_review_covers_event_item_and_foreshadowing_without_changing_claim_ids(confirmed):
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
    body = "宁安取出一张照片。\n照片里的人有着与宁安相同的脸。\n林悦说照片上的人就是宁安。"
    body += ("\n叙述确认那正是宁安去年在桥上等人时由母亲拍的照片。" if confirmed
             else "\n宁安从没去过那座桥；照片中的人是谁仍然没有答案。")
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_digest=hashlib.sha256(body.encode()).hexdigest(), source_review_complete=True,
        characters=[{"name": "宁安"}, {"name": "林悦"}], present_characters=[], events=[
            {"summary": "宁安观察到：照片上的人是宁安，去年在桥上等人", "type": "其他", "actor": "宁安",
             "participants": ["宁安"], "evidence": body.splitlines()[0], "narrative_frame": "current"}],
        item_events=[{"item_name": "照片", "item_type": "照片", "action": "发现", "actor": "宁安",
             "description": "照片上的人是宁安本人，去年在桥上等人"}],
        foreshadowing=[{"name": "本人过去到桥的原因", "content": "照片中的人就是宁安，去年到桥的原因未解",
             "status": "pending", "seed_evidence": body.splitlines()[1]}])
    before = fact.model_dump()
    before_ids = {claim["id"] for claim in collect_claims(fact)}

    class IdentityBoundaryReviewer:
        async def generate(self, **kwargs):
            prompt = json.loads(kwargs["prompt"])
            if "event_parties" in kwargs["format"]["properties"]:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n, "role": "executor",
                    "source_line": len(body.splitlines()), "reason": "明确过去身份及经历，不冒当前身体在场"}
                    for n in q["people"]]} for q in prompt["queries"]]}, LlmUsage()
            if "premises" in kwargs["format"]["properties"]:
                return {"premises":[{"id":claim["id"],"verdict":"supported" if confirmed else "uncertain",
                    "reason":"独立叙述确认" if confirmed else "同脸未定身份","source_lines":[len(body.splitlines())],
                    "assertions":[{"candidate_span":claim["claim"],"basis":"narrated_fact","source_line":len(body.splitlines())}]}
                    for claim in prompt["claims"]]},LlmUsage(1,1,2)
            if "image_premises" in kwargs["format"]["properties"]:
                return {"image_premises":[{"id":claim["id"],
                    "basis":"narrator_confirmed_identity" if confirmed else "similarity_only",
                    "source_line":len(body.splitlines()) if confirmed else None,
                    "reason":"独立确认" if confirmed else "只见同脸"}for claim in prompt["claims"]]},LlmUsage(1,1,2)
            if "item_sources" in kwargs["format"]["properties"]:
                return {"item_sources": [{"id": claim["id"], "source_frame": "current",
                    "description_keeps_source": True, "source_line": 1,
                    "reason": "当前取出照片实物，图内历史已由原条目限定"} for claim in prompt["claims"]]}, LlmUsage()
            if "item_actions" in kwargs["format"]["properties"]:
                return {"item_actions": [{"id": c["id"], "full_action_supported": True,
                    "source_line": len(body.splitlines()), "reason": "夹具独立明确同一身份和旧经历"}
                    for c in prompt["claims"]]}, LlmUsage()
            if "item_source_actions" in kwargs["format"]["properties"]:
                return {"item_source_actions": [{"id": row["id"], "actions": [body.splitlines()[-1]],
                    "source_line": len(body.splitlines()), "reason": "夹具明确实际身份和旧经历"}
                    for row in prompt["queries"]]}, LlmUsage()
            assert [line["text"] for line in prompt["source_lines"]] == body.splitlines()
            assert "前两项成立不证明后两项" in kwargs["system"]
            assert "这些规则同时用于event、item.description、foreshadowing" in kwargs["system"]
            assert "独立的明确身份确认" in kwargs["system"]
            return {"decisions": [{"id": claim["id"], "verdict": "supported" if confirmed else "uncertain",
                "reason": "独立叙述确认身份和经历" if confirmed else "只有同脸与人物主张，后文否认到访，不能确定同人",
                "support_line": len(body.splitlines()) if confirmed else None, "category": "other",
                "counter_line": None, "replacement_claim": None, "replacement_line": None,
                "replacement_category": None} for claim in prompt["claims"]]}, LlmUsage(2, 3, 5)

    await review_source_support(fact, body, IdentityBoundaryReviewer())
    assert review_complete(fact)
    assert {claim["id"] for claim in collect_claims(fact)} == before_ids
    assert fact.events[0].summary == before["events"][0]["summary"]
    assert fact.item_events[0].description == before["item_events"][0]["description"]
    assert fact.foreshadowing[0].content == before["foreshadowing"][0]["content"]
    consumed = project_semantic_fact(fact)
    assert bool(consumed.events) == confirmed
    assert bool(consumed.item_events) == confirmed
    assert bool(consumed.foreshadowing) == confirmed
@pytest.mark.parametrize("claim,expected", [
    ("监控录像显示一个穿灰夹克的人离开，但宁安不知道此人是谁", False),
    ("照片中的人是谁仍然没有答案", False),
    ("宁安无法确认照片中的人是自己", False),
    ("照片中的人就是宁安，但其来历不明", True),
    ("宁安知道照片中的人是林悦", True),
])
def test_image_identity_gate_distinguishes_an_unknown_question_from_a_positive_premise(claim, expected):
    from src.extraction.semantic_review import _image_identity_premise
    assert _image_identity_premise(claim, {"宁安", "林悦"}) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("attributed", [False, True])
async def test_quoted_concept_support_does_not_erase_a_viewpoint_qualifier(attributed):
    body = '“多喝水就能把血变多。”宁安说。'
    definition = '宁安认为多喝水能把血变多' if attributed else '多喝水能把血变多'
    fact = ChapterFact(novel_id='qa', chapter_id=1, source_review_complete=True,
        source_digest=hashlib.sha256(body.encode()).hexdigest(),
        new_concepts=[{'name':'喝水增血', 'category':'人物经验', 'definition':definition}])

    class Client:
        async def generate(self, **kwargs):
            if 'definitions' in kwargs['format']['properties']:
                return {'definitions': [{'id': c['id'], 'basis': 'qualified_claim', 'source_line': 1,
                    'reason': '原文确实有该观点，最终限定词仍由共同审核核对'}
                    for c in json.loads(kwargs['prompt'])['claims']]}, LlmUsage()
            return {'decisions':[{'id': c['id'], 'verdict':'supported', 'reason':'原文台词出现',
                'support_line':1, 'category':'other'}for c in json.loads(kwargs['prompt'])['claims']]}, LlmUsage()

    await review_source_support(fact, body, Client())
    assert review_complete(fact)
    assert len(project_semantic_fact(fact).new_concepts) == int(attributed)
    assert fact.new_concepts[0].definition == definition


@pytest.mark.parametrize("supported", [False, True])
def test_source_replacement_retains_clear_event_only_after_its_own_review(supported):
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, claim_identity, claim_id, _domain_claim
    from src.models.chapter_fact import EventFact, FactSemanticReview
    original = EventFact(summary="林娜给陈屿打电话", actor="林娜", participants=["林娜", "陈屿"], location="陈屿家",
        evidence="林娜在车里打电话给陈屿。", narrative_frame="current", type="社交")
    corrected = original.model_copy(update={"location": "车里"})
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True, events=[original], semantic_reviews=[])
    old = claim_identity("event", original.summary, original.evidence, original.actor,
        target=json.dumps({"participants": sorted(original.participants), "location": original.location}, ensure_ascii=False, sort_keys=True, separators=(",", ":")), narrative_frame="current")
    replacement = claim_identity("event_replacement", _domain_claim(corrected), subject=_domain_claim(original), narrative_frame="current")
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim_id(old), **old, verdict="rejected", reason="原地点不符"),
        FactSemanticReview(claim_id=claim_id(replacement), **replacement, verdict="supported" if supported else "rejected", reason="新地点另行源核")]
    view = project_semantic_fact(fact)
    assert bool(view.events) == supported
    if supported:
        assert view.events[0].location == "车里"
        assert project_semantic_fact(view).events[0].location == "车里"
        fact.events[0].location = "另一处"
        assert not project_semantic_fact(fact).events
    else:
        assert fact.events[0].location == "陈屿家"


@pytest.mark.parametrize("supported", [False, True])
def test_real_last_place_replacement_is_bound_to_original_snapshot_and_independent_proof(supported):
    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, claim_identity, claim_id, _domain_claim, _scene_claim, _scene_sources
    from src.models.chapter_fact import SceneContextFact, FactSemanticReview
    original = SceneContextFact(location="桥尾", location_evidence="沈宁往桥尾走。", narrative_frame="current")
    corrected = SceneContextFact(location="桥面人行道", location_evidence="沈宁踩着桥面人行道。", narrative_frame="current")
    fact = ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True, scene_contexts=[original], semantic_reviews=[])
    old = claim_identity("scene", _scene_claim(original), target=_scene_sources(original), narrative_frame="current")
    new = claim_identity("scene_replacement", _domain_claim(corrected), subject=_domain_claim(original), narrative_frame="current")
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim_id(old), **old, verdict="rejected", reason="未到桥尾"),
        FactSemanticReview(claim_id=claim_id(new), **new, verdict="supported" if supported else "rejected", reason="真实桥面位置另行复核")]
    view = project_semantic_fact(fact)
    assert bool(view.scene_contexts) == supported
    if supported:
        assert view.scene_contexts[0].location == "桥面人行道"
        assert project_semantic_fact(view).scene_contexts[0].location == "桥面人行道"
        original.location_evidence = "改过的原证据"
        assert not project_semantic_fact(fact).scene_contexts
    assert original.location == "桥尾"


@pytest.mark.asyncio
async def test_claim_batch_cut_off_at_the_output_cap_is_split_instead_of_losing_every_decision(monkeypatch):
    body = "宁安坐在椅子上，陈屿站在门口。"

    def fact_with_four_claims():
        return ChapterFact(novel_id="qa", chapter_id=7, source_review_complete=True,
            source_digest=hashlib.sha256(body.encode()).hexdigest(), present_characters=["宁安", "陈屿"],
            characters=[{"name": "宁安", "appearance": "坐在椅子上", "appearance_evidence": "宁安坐在椅子上。",
                "appearance_frame": "current", "emotions": [], "attitudes": []},
                {"name": "陈屿", "appearance": "站在门口", "appearance_evidence": "陈屿站在门口。",
                "appearance_frame": "current", "emotions": [], "attitudes": []}])

    class TruncatingReviewer:
        max_output_tokens = 16384

        def __init__(self):
            self.batches = []

        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "presence_contexts" in kwargs["format"]["properties"]:
                return {"presence_contexts": [{"id": query["id"], "context": "current_entity", "source_line": 1,
                    "reason": "本文实际现场人物"} for query in payload["queries"]]}, LlmUsage()
            claims = payload["claims"]
            self.batches.append([claim["id"] for claim in claims])
            if len(claims) > 2:
                error = LLMOutputTruncatedError("structured output reached the provider limit")
                error.usage = LlmUsage(7, 8, 15)
                raise error
            return {"decisions": [{"id": claim["id"],
                "verdict": "supported" if claim["kind"] == "presence" else "rejected",
                "reason": "本章原句" if claim["kind"] == "presence" else "人物动作不属于持续状态",
                "support_line": 1 if claim["kind"] == "presence" else None,
            } for claim in claims], "additional_present": []}, LlmUsage(10, 5, 15)

    async def without_splitting(llm, build_request, items, *, response_key):
        return await llm.generate(**build_request(items, split=False))

    # Without the split, one cut-off reply cancels the whole batch and the
    # chapter keeps no decision at all: that is the behaviour being replaced.
    monkeypatch.setattr(semantic_module, "generate_split_on_truncation", without_splitting)
    whole_batch = TruncatingReviewer()
    lost = fact_with_four_claims()
    await review_source_support(lost, body, whole_batch)
    assert whole_batch.batches == [[claim["id"] for claim in collect_claims(lost)]]
    assert not review_complete(lost) and lost.semantic_reviews is None

    monkeypatch.undo()
    split_reviewer = TruncatingReviewer()
    fact = fact_with_four_claims()
    await review_source_support(fact, body, split_reviewer)
    assert review_complete(fact)
    assert [len(batch) for batch in split_reviewer.batches] == [4, 2, 2]
    assert sorted(claim_id for batch in split_reviewer.batches[1:] for claim_id in batch) == sorted(
        split_reviewer.batches[0])
