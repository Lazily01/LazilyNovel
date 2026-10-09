"""Source truth distinguishes visibility, physical contents and temporary acts."""
import hashlib
import json

import pytest

from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION, project_semantic_fact, review_complete, review_source_support
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ChapterFact


def candidate(body, **values):
    return ChapterFact(novel_id="qa", chapter_id=1, memory_contract_version=MEMORY_CONTRACT_VERSION,
        source_review_complete=True, source_digest=hashlib.sha256(body.encode()).hexdigest(), **values)


@pytest.mark.asyncio
@pytest.mark.parametrize("body,time,expected", [
    ("手机上有一条未读短信，时间显示03:17。", "03:17", ""),
    ("手机的通话记录显示03:17有个未接来电。", "03:17", ""),
    ("老人说：‘你还有五十五分钟。’", "你还有五十五分钟", ""),
    ("她读完03:17的消息，又看了眼手机当前时间04:05。", "04:05", "04:05"),
])
async def test_read_projection_filters_record_timestamp_even_with_mistaken_current_verdict(body, time, expected):
    fact = candidate(body, scene_contexts=[{"narrative_frame": "current", "time": time,
        "time_evidence": body, "location": "", "environment": ""}])

    class OverconfidentVerifier:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            return {"decisions": [{"id": claim["id"], "verdict": "supported", "reason": "手机显示时间",
                "support_line": 1, "category": "current_time" if claim["kind"] == "time" else "other"}
                for claim in claims]}, LlmUsage()

    await review_source_support(fact, body, OverconfidentVerifier())
    assert review_complete(fact)
    projected = project_semantic_fact(fact)
    assert projected.scene_contexts[0].time == expected
    assert fact.scene_contexts[0].time == time


@pytest.mark.asyncio
@pytest.mark.parametrize("body,category,kept", [
    ("周航说：‘林老板让我来取文件。’", "oneoff_agency", False),
    ("周航是林宁的雇员，任职三年，今天又来取文件。", "confirmed_persistent", True),
])
async def test_oneoff_delegation_does_not_prove_persistent_hierarchy(body, category, kept):
    fact = candidate(body, relationships=[{"person_a": "周航", "person_b": "林宁",
        "relation_type": "上下级", "is_new": True, "evidence": body}])

    class RelationshipVerifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "relationship_contexts" in kwargs["format"]["properties"]:
                return {"relationship_contexts": [{"id": row["id"], "category": category,
                    "source_line": 1, "reason": "全文区分明确任职与一次受托",
                    "assignment_evidence": body if kept else None,
                    "assignment_basis": "narrated_role" if kept else "inferred"}
                    for row in payload["claims"]]}, LlmUsage()
            return {"decisions": [{"id": row["id"], "verdict": "supported", "reason": "有老板称呼并来取文件",
                "support_line": 1, "category": "established_reference"} for row in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, RelationshipVerifier())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).relationships) is kept
    assert fact.relationships[0].relation_type == "上下级"


@pytest.mark.asyncio
async def test_missing_persistent_relationship_review_preserves_paid_candidate_without_publishing():
    body = "周航说：‘林老板让我来取文件。’"
    fact = candidate(body, relationships=[{"person_a": "周航", "person_b": "林宁",
        "relation_type": "上下级", "is_new": True, "evidence": body}])

    class IncompleteVerifier:
        async def generate(self, **kwargs):
            if "relationship_contexts" in kwargs["format"]["properties"]:
                return {"relationship_contexts": []}, LlmUsage()
            return {"decisions": [{"id": row["id"], "verdict": "supported", "reason": "有老板称呼",
                "support_line": 1, "category": "established_reference"}
                for row in json.loads(kwargs["prompt"])["claims"]]}, LlmUsage()

    await review_source_support(fact, body, IncompleteVerifier())
    assert not review_complete(fact)
    assert fact.relationships[0].relation_type == "上下级"
    assert not project_semantic_fact(fact).relationships


@pytest.mark.asyncio
async def test_persistent_role_confirmation_requires_source_assignment_not_model_reason():
    body = "周航说：‘林老板让我来取文件。’\n林宁说：‘我不跟送文件的人谈这些。’"
    fact = candidate(body, relationships=[{"person_a": "周航", "person_b": "林宁",
        "relation_type": "上下级", "is_new": True, "evidence": body.splitlines()[0]}])

    class InventedRoleVerifier:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            if "relationship_contexts" in kwargs["format"]["properties"]:
                return {"relationship_contexts": [{"id": row["id"], "category": "confirmed_persistent",
                    "source_line": 1, "reason": "取文件并被称送文件的人，推断长期员工身份",
                    "assignment_evidence": "周航是林宁的员工", "assignment_basis": "narrated_role"}
                    for row in claims]}, LlmUsage()
            return {"decisions": [{"id": row["id"], "verdict": "supported", "reason": "认为是员工",
                "support_line": 1, "category": "established_reference"} for row in claims]}, LlmUsage()

    await review_source_support(fact, body, InventedRoleVerifier())
    assert not project_semantic_fact(fact).relationships
    assert fact.relationships[0].relation_type == "上下级"


@pytest.mark.asyncio
async def test_event_party_identity_protocol_retries_alias_without_silently_merging_it():
    body = "宁安看见街对面的车，想起周航开过这辆车。"
    fact = candidate(body, events=[{"summary": "宁安看见街对面的车，想起周航开过这辆车",
        "type": "其他", "actor": "宁安", "participants": ["宁安", "周航"],
        "evidence": body, "narrative_frame": "current"}])

    class IdentityRepairVerifier:
        bad_sent = False
        repaired = False

        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "event_parties" in kwargs["format"]["properties"]:
                entries = []
                for query in payload["queries"]:
                    names = query["people"]
                    roles = []
                    for name in names:
                        returned = name
                        if name == "周航" and not self.bad_sent:
                            returned = "周师傅"
                        elif name == "周航":
                            assert payload["protocol_errors"]
                            self.repaired = True
                        roles.append({"person": returned, "role": "executor" if name == "宁安" else "topic_only",
                            "source_line": 1, "reason": "宁安观察，周航仅旧经历话题"})
                    entries.append({"id": query["id"], "roles": roles})
                self.bad_sent = True
                return {"event_parties": entries}, LlmUsage()
            return {"decisions": [{"id": row["id"], "verdict": "supported", "reason": "有原句",
                "support_line": 1, "category": "single_actor"}
                for row in payload["claims"]]}, LlmUsage()

    verifier = IdentityRepairVerifier()
    await review_source_support(fact, body, verifier)
    assert verifier.repaired and review_complete(fact)
    assert project_semantic_fact(fact).events[0].participants == ["宁安"]


@pytest.mark.asyncio
async def test_item_action_is_compared_against_blind_source_object_and_destination():
    body = "林宁端着纸盒走到柜前，把钥匙按了进去。钥匙穿过盒盖裂缝，落在盒底。"
    fact = candidate(body, item_events=[{"item_name": "纸盒", "item_type": "容器", "action": "使用",
        "actor": "林宁", "description": "林宁把纸盒投入柜内"}])

    class WrongObjectVerifier:
        blind_called = False

        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "item_source_actions" in kwargs["format"]["properties"]:
                assert all("claim" not in row and "description" not in row for row in payload["queries"])
                self.blind_called = True
                return {"item_source_actions": [{"id": row["id"], "source_line": 1,
                    "actions": ["林宁端纸盒到柜前，钥匙放进纸盒；没有将纸盒投入柜内"],
                    "reason": "次句明确钥匙最终在盒底"} for row in payload["queries"]]}, LlmUsage()
            if "item_actions" in kwargs["format"]["properties"]:
                return {"item_actions": [{"id": row["id"], "full_action_supported": not self.blind_called,
                    "source_line": 1, "reason": "盒子存在不能支持盒子入柜"} for row in payload["claims"]]}, LlmUsage()
            return {"decisions": [{"id": row["id"], "verdict": "supported", "reason": "有使用纸盒",
                "support_line": 1, "category": "other"} for row in payload["claims"]]}, LlmUsage()

    verifier = WrongObjectVerifier()
    await review_source_support(fact, body, verifier)
    assert verifier.blind_called and review_complete(fact)
    assert not project_semantic_fact(fact).item_events
    assert fact.item_events[0].description == "林宁把纸盒投入柜内"


@pytest.mark.asyncio
@pytest.mark.parametrize("body,item,description,summary,actor,frame", [
    ("林宁提着一只皮箱。\n周航说：‘我出三百万元。’", "皮箱", "内装三百万元现金",
     "周航报价三百万元", "周航", "current"),
    ("林宁拆开信封。\n信上写着：‘卡里存了五十万元。’", "银行卡", "卡内余额五十万元",
     "信中称卡里存了五十万元", None, "reported"),
])
async def test_price_or_letter_does_not_prove_cash_contents_or_actual_balance(body, item, description, summary, actor, frame):
    fact = candidate(body, item_events=[{"item_name": item, "item_type": "物品", "action": "出现",
        "description": description}], events=[{"summary": summary, "actor": actor, "type": "其他",
        "evidence": body.splitlines()[1], "narrative_frame": frame}])

    class Verifier:
        async def generate(self, **kwargs):
            assert "容器的存在加一笔报价" in kwargs["system"]
            assert "信中声称卡内余额" in kwargs["system"]
            return {"decisions": [{"id": claim["id"], "verdict": "rejected" if claim["kind"] == "item" else "supported",
                "reason": "报价/报告只支持言语内容，不证明财物结果", "support_line": 2,
                "category": "single_actor"} for claim in json.loads(kwargs["prompt"])["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    projected = project_semantic_fact(fact)
    assert not projected.item_events and len(projected.events) == 1
    assert projected.events[0].narrative_frame == frame
    assert fact.item_events[0].description == description


@pytest.mark.asyncio
@pytest.mark.parametrize("state,category", [("林宁穿灰衣，拖着行李箱走路", "mixed"), ("林宁走路摇晃", "action")])
async def test_state_classifier_cannot_promote_outfit_plus_action_or_walking_posture(state, category):
    body = state + "。"
    fact = candidate(body, characters=[{"name": "林宁", "appearance": state,
        "appearance_evidence": body, "appearance_frame": "current"}],
        events=[{"summary": "林宁走路", "actor": "林宁", "type": "其他",
                 "evidence": body, "narrative_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "states" in kwargs["format"]["properties"]:
                assert "外貌加动作" in kwargs["system"] and "走路姿态=action" in kwargs["system"]
                return {"states": [{"id": item["id"], "category": category,
                    "reason": "暂时动作不是持续状态"} for item in payload["claims"]]}, LlmUsage()
            return {"decisions": [{"id": item["id"], "verdict": "supported", "reason": "确实有源",
                "support_line": 1, "category": "appearance" if item["kind"] == "state" else "single_actor"}
                for item in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    projected = project_semantic_fact(fact)
    assert projected.characters[0].appearance is None
    assert len(projected.events) == 1 and fact.characters[0].appearance == state


@pytest.mark.asyncio
@pytest.mark.parametrize("wakes_later", [False, True])
async def test_loss_of_consciousness_is_resulting_condition_only_until_source_recovery(wakes_later):
    body = "沈宁在门口失去了知觉。" + ("\n她醒来后起身离开。" if wakes_later else "")
    fact = candidate(body, present_characters=["沈宁"], characters=[{
        "name": "沈宁", "presence_evidence": body.splitlines()[0], "presence_frame": "current",
        "appearance": "失去知觉", "appearance_evidence": body.splitlines()[0], "appearance_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "presence_contexts" in kwargs["format"]["properties"]:
                return {"presence_contexts": [{"id": q["id"], "context": "current_entity",
                    "source_line": 1, "reason": "明确当前身体状态，不是资料中的人"} for q in payload["queries"]]}, LlmUsage()
            claims = payload["claims"]
            if "states" in kwargs["format"]["properties"]:
                assert "昏厥" in kwargs["system"] and "醒来" in kwargs["system"]
                return {"states": [{"id": c["id"], "category": "persistent_state", "reason": "失去知觉后的身体处境"}
                                   for c in claims]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "rejected" if wakes_later and c["kind"] == "state" else "supported",
                "reason": "后文恢复意识" if wakes_later else "章末身体状态有据", "support_line": 2 if wakes_later else 1,
                "category": "persistent_state" if c["kind"] == "state" else "other"} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).characters[0].appearance == (None if wakes_later else "失去知觉")


@pytest.mark.asyncio
@pytest.mark.parametrize("defined_in_source", [False, True])
async def test_familiar_technical_term_does_not_supply_an_undefined_book_rule(defined_in_source):
    body = ("教员说许安不会蓝纹染色。" if not defined_in_source else
            "蓝纹染色能区分书中的两种菌类：甲菌变蓝，乙菌保持白色。")
    definition = "一种用于区分甲菌与乙菌的染色方法，甲菌变蓝，乙菌保持白色。"
    fact = candidate(body, new_concepts=[{"name": "蓝纹染色", "category": "技术", "definition": definition}])

    class Verifier:
        async def generate(self, **kwargs):
            rows = json.loads(kwargs["prompt"])["claims"]
            if "definitions" in kwargs["format"]["properties"]:
                assert "术语" in kwargs["system"] and "常识" in kwargs["system"]
                return {"definitions": [{"id": c["id"], "basis": "source_defined" if defined_in_source else "term_only",
                    "source_line": 1, "reason": "源定义与仅提名分别核对"} for c in rows]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "reason": "模拟名词熟悉导致整条过宽通过", "category": "other"} for c in rows]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).new_concepts) == defined_in_source
    assert fact.new_concepts[0].definition == definition


@pytest.mark.asyncio
@pytest.mark.parametrize("attributed", [False, True])
async def test_qualified_source_definition_keeps_unproven_character_theory(attributed):
    body = '教员说：“蓝纹染色能让甲菌变蓝。”'
    fact = candidate(body, new_concepts=[{'name': '蓝纹染色', 'category': '技术',
        'definition': '教员声称蓝纹染色能让甲菌变蓝，原理未确认。' if attributed else '蓝纹染色能让甲菌变蓝。'}])

    class Model:
        async def generate(self, **kwargs):
            rows = json.loads(kwargs['prompt'])['claims']
            if 'definitions' in kwargs['format']['properties']:
                return {'definitions': [{'id': c['id'], 'basis': 'qualified_claim', 'source_line': 1,
                    'reason': '只是保留原文观点，没升级世界机制'} for c in rows]}, LlmUsage()
            return {'decisions': [{'id': c['id'], 'verdict': 'supported', 'support_line': 1,
                'reason': '有据原文主张', 'category': 'other'} for c in rows]}, LlmUsage()

    await review_source_support(fact, body, Model())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).new_concepts) == attributed


@pytest.mark.asyncio
@pytest.mark.parametrize("qualified", [False, True])
async def test_childhood_item_flow_requires_historical_source_in_description(qualified):
    body = "他想起上幼儿园时的旧事。\n那年星期天回家，他带来一瓶药水。\n如今他正在办公室里。"
    description = ("童年回忆中，" if qualified else "") + "他星期天回家后带来一瓶药水。"
    fact = candidate(body, item_events=[{"item_name": "药水", "item_type": "药水", "action": "出现",
        "actor": None, "recipient": None, "description": description}])

    class Model:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "item_source_actions" in kwargs["format"]["properties"]:
                return {"item_source_actions": [{"id": row["id"], "actions": ["童年回忆中带来一瓶药水"],
                    "source_line": 2, "reason": "完整原文回忆范围内的实际带来行为"} for row in payload["queries"]]}, LlmUsage()
            rows = payload["claims"]
            if "item_actions" in kwargs["format"]["properties"]:
                return {"item_actions": [{"id": c["id"], "full_action_supported": True, "source_line": 2,
                    "reason": "原文明示回忆中带来药水，动作出现有据"} for c in rows]}, LlmUsage()
            if "item_sources" in kwargs["format"]["properties"]:
                assert "主叙事" in kwargs["system"] and "回忆" in kwargs["system"]
                return {"item_sources": [{"id": c["id"], "source_frame": "flashback", "description_keeps_source": qualified,
                    "source_line": 2, "reason": "属于明确童年插叙，非当下新物"} for c in rows]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 2,
                "reason": "模拟只核带来药水，忽略来源层", "category": "other"} for c in rows]}, LlmUsage()

    await review_source_support(fact, body, Model())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).item_events) == qualified
    assert fact.item_events[0].description == description


@pytest.mark.asyncio
async def test_current_visible_silent_people_are_present_but_photo_subjects_are_not():
    body = "周航看到林宁穿着新棉袄站在眼前。\n墙上照片里的阿远也穿着棉袄。"
    fact = candidate(body, present_characters=["林宁", "阿远"], characters=[
        {"name": "林宁", "presence_evidence": body.splitlines()[0], "presence_frame": "current"},
        {"name": "阿远", "presence_evidence": body.splitlines()[1], "presence_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            if "presence_contexts" in kwargs["format"]["properties"]:
                return {"presence_contexts": [{"id": q["id"], "context": "current_entity",
                    "source_line": 1, "reason": "源现场可见人物"} for q in json.loads(kwargs["prompt"])["queries"]]}, LlmUsage()
            assert "不用B讲话或自己主动行动才算presence" in kwargs["system"]
            return {"decisions": [{"id": claim["id"], "verdict": "supported" if claim["subject"] == "林宁" else "rejected",
                "reason": "在场可见真人成立，照片中的人不是当前真人", "support_line": 1,
                "category": "other"} for claim in json.loads(kwargs["prompt"])["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).present_characters == ["林宁"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse,parent_supported", [(True, True), (False, True), (True, False)])
async def test_contains_direction_cannot_contradict_an_independently_supported_parent(reverse, parent_supported):
    body = "小庭在东馆内。" if parent_supported else "东馆内包含小庭；东馆并不在小庭里面。"
    source, target = ("小庭", "东馆") if reverse else ("东馆", "小庭")
    fact = candidate(body, locations=[{"name": "小庭", "type": "庭院", "parent": "东馆",
        "parent_evidence": body, "role": "setting"}], spatial_relationships=[{
        "source": source, "target": target, "relation_type": "contains", "value": "contains",
        "narrative_evidence": body}])

    class Verifier:
        async def generate(self, **kwargs):
            if "place_contexts" in kwargs["format"]["properties"]:
                return {"place_contexts": [{"id": q["id"], "basis": "actual_position", "source_line": 1,
                    "reason": "源直接描写的实际布局"} for q in json.loads(kwargs["prompt"])["queries"]]}, LlmUsage()
            claims = json.loads(kwargs["prompt"])["claims"]
            return {"decisions": [{"id": c["id"], "verdict": "rejected" if c["kind"] == "place_profile" and not parent_supported else "supported",
                "support_line": 1, "category": "other", "reason": "模拟审核把包含当无方向关系；未支持档案不能作为校验依据"}
                for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).spatial_relationships) == (not reverse or not parent_supported)
    assert fact.spatial_relationships[0].source == source
    assert fact.spatial_relationships[0].target == target


@pytest.mark.asyncio
@pytest.mark.parametrize("quoted", [False, True])
async def test_sentence_split_inside_speech_cannot_certify_an_unattributed_mechanism(quoted):
    body = ('教员说：“蓝纹染色能让甲菌变蓝。这种染色能区分两种菌类。”' if quoted else
        '教员说：“我不知道蓝纹染色有什么用。”\n蓝纹染色能区分两种菌类：甲菌变蓝，乙菌不变。')
    definition = "蓝纹染色能够区分两种菌类。"
    fact = candidate(body, new_concepts=[{"name": "蓝纹染色", "category": "技术", "definition": definition}])

    class Verifier:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs["prompt"])["claims"]
            if "definitions" in kwargs["format"]["properties"]:
                return {"definitions": [{"id": c["id"], "basis": "source_defined", "source_line": 2,
                    "reason": "模拟将引文中第二句当独立叙述定义"} for c in claims]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 2,
                "category": "other", "reason": "源句确实存在，待保留完整引语边界"} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).new_concepts) == (not quoted)
    assert fact.new_concepts[0].definition == definition


@pytest.mark.parametrize("body,line,quoted", [
    ('林宁说：“第一句。第二句。”随后灯亮了。', 1, False),
    ('林宁说：“第一句。第二句。”随后灯亮了。', 2, False),
    ('林宁说：“第一句。第二句。”\n随后灯亮了。', 2, True),
    ('第一句。\n林宁说：“第一句。第二句。”', 3, True),
    ('技术名为“蓝纹”。它可以让甲菌变蓝。', 2, False),
    ('蓝纹染色能区分两种菌类。', True, False),
    ('蓝纹染色能区分两种菌类。', 9, False),
])
def test_quotation_provenance_is_bound_to_selected_unit_not_nearby_quote(body, line, quoted):
    from src.extraction.semantic_review import _source_unit_is_quoted
    assert _source_unit_is_quoted(body, line) == quoted


@pytest.mark.asyncio
@pytest.mark.parametrize("correct_target", [False, True])
async def test_inferred_attitude_requires_independent_evaluated_person_not_speech_recipient(correct_target):
    body = '沈宁看着宁安帮别人搬宁安自己的桌子。\n沈宁对周航说：“真有这种人，帮别人搬自己东西。”'
    target = "宁安" if correct_target else "周航"
    fact = candidate(body, present_characters=["沈宁", "宁安", "周航"], characters=[{"name": "沈宁", "attitudes": [{
        "target": target, "label": "不满", "evidence": body if correct_target else body.splitlines()[1],
        "narrative_frame": "current", "basis": "behavior"}], "presence_evidence": body.splitlines()[1], "presence_frame": "current"},
        {"name": "宁安", "presence_evidence": body.splitlines()[0], "presence_frame": "current"},
        {"name": "周航", "presence_evidence": body.splitlines()[1], "presence_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "presence_contexts" in kwargs["format"]["properties"]:
                return {"presence_contexts": [{"id": q["id"], "context": "current_entity",
                    "source_line": 1, "reason": "三个人现场动作"} for q in payload["queries"]]}, LlmUsage()
            if "attitude_targets" in kwargs["format"]["properties"]:
                claims = payload["queries"]
                assert all("target" not in c and "label" not in c for c in claims)
                return {"attitude_targets": [{"id": c["id"], "evaluated_target": "宁安",
                    "source_line": 1, "reason": "被评论动作的执行者是宁安，周航只是接收说话"} for c in claims]}, LlmUsage()
            claims = payload["claims"]
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 2,
                "category": "other", "reason": "模拟把发言接收者当评价对象"} for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    subject = next(p for p in project_semantic_fact(fact).characters if p.name == "沈宁")
    assert bool(subject.attitudes) == correct_target
    assert fact.characters[0].attitudes[0].target == target


@pytest.mark.asyncio
@pytest.mark.parametrize("known_origin", [False, True])
async def test_phone_origin_is_not_recipient_home_even_if_broad_reviewer_approves(known_origin):
    body = "林娜在车里打电话给陈屿。" if known_origin else "陈屿睡得迷迷糊糊，林娜打来了电话。"
    location = "车里" if known_origin else "陈屿的住处"
    fact = candidate(body, characters=[{"name": "林娜"}, {"name": "陈屿"}], events=[{
        "summary": "林娜打电话给陈屿", "type": "社交", "actor": "林娜", "participants": ["林娜", "陈屿"],
        "location": location, "evidence": body, "narrative_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "event_parties" in kwargs["format"]["properties"]:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n,
                    "role": "executor" if n == "林娜" else "interlocutor", "source_line": 1,
                    "reason": "源明确正在通话"} for n in q["people"]]} for q in payload["queries"]]}, LlmUsage()
            if "event_origins" in kwargs["format"]["properties"]:
                assert all("location" not in q and "summary" not in q for q in payload["queries"])
                return {"event_origins": [{"id": q["id"], "location_known": known_origin,
                    "actual_location": "车里" if known_origin else None,
                    "source_line": 1 if known_origin else None, "reason": "来电者位置已写" if known_origin else "电话不证明同地，睡眠不证明住处"}
                    for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "single_actor", "reason": "模拟候选地点锚定导致误通过"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).events[0].location == (location if known_origin else None)
    assert fact.events[0].location == location


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,broken", [("attitude", "missing"), ("attitude", "duplicate"),
    ("event", "missing"), ("event", "duplicate")])
async def test_secondary_target_or_origin_protocol_never_falls_back_to_broad_support(kind, broken):
    body = "林娜在车里打电话给陈屿，并说自己关心陈屿。"
    values = ({"characters": [{"name": "林娜", "attitudes": [{"target": "陈屿", "label": "关心",
        "evidence": body, "basis": "explicit", "narrative_frame": "current"}]}, {"name": "陈屿"}]} if kind == "attitude" else
        {"characters": [{"name": "林娜"}, {"name": "陈屿"}], "events": [{"summary": "林娜打电话给陈屿",
        "actor": "林娜", "participants": ["林娜", "陈屿"], "location": "车里", "evidence": body,
        "narrative_frame": "current", "type": "社交"}]})
    fact = candidate(body, **values)
    before = fact.model_dump()

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            key = "attitude_targets" if kind == "attitude" else "event_origins"
            if key in kwargs["format"]["properties"]:
                q = payload["queries"][0]
                entry = {"id": q["id"], "source_line": 1, "reason": "模拟不完整独立协议"}
                entry.update({"evaluated_target": "陈屿"} if kind == "attitude" else {"location_known": True, "actual_location": "车里"})
                return {key: [] if broken == "missing" else [entry, entry]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "single_actor", "reason": "宽泛通过不得兜底"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert not review_complete(fact)
    projected = project_semantic_fact(fact)
    assert not projected.events if kind == "event" else not projected.characters[0].attitudes
    assert fact.model_dump(exclude={"semantic_reviews"}) == {k: v for k, v in before.items() if k != "semantic_reviews"}


@pytest.mark.asyncio
async def test_shared_remote_event_cannot_bypass_origin_check_with_null_actor():
    body = "陈屿睡得迷迷糊糊，林娜打来了电话。"
    fact = candidate(body, characters=[{"name": "林娜"}, {"name": "陈屿"}], events=[{
        "summary": "林娜与陈屿通电话", "type": "社交", "actor": None, "participants": ["林娜", "陈屿"],
        "location": "陈屿的住处", "evidence": body, "narrative_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "event_parties" in kwargs["format"]["properties"]:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n, "role": "interlocutor",
                    "source_line": 1, "reason": "原文真实双方通话"} for n in q["people"]]}
                    for q in payload["queries"]]}, LlmUsage()
            if "event_origins" in kwargs["format"]["properties"]:
                return {"event_origins": [{"id": q["id"], "location_known": False,
                    "actual_location": None,
                    "source_line": None, "reason": "双方通话的真实场所并未写出"} for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "multi_actor", "reason": "模拟共享actor空值的宽泛支持"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).events[0].location is None
    assert fact.events[0].actor is None and fact.events[0].location == "陈屿的住处"


@pytest.mark.asyncio
async def test_nonhuman_located_event_retains_explicit_source_origin():
    body = "便利店里，街机屏幕亮了。"
    fact = candidate(body, events=[{"summary": "街机屏幕亮了", "actor": None, "participants": [],
        "location": "便利店里", "evidence": body, "narrative_frame": "current", "type": "其他"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "event_origins" in kwargs["format"]["properties"]:
                assert payload["queries"][0]["actor"] == ""
                return {"event_origins": [{"id": q["id"], "location_known": True, "source_line": 1,
                    "actual_location": "便利店里",
                    "reason": "非人物现象的实际位置明示为便利店"} for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "other", "reason": "实际设备现象"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).events[0].actor is None
    assert project_semantic_fact(fact).events[0].location == "便利店里"


@pytest.mark.asyncio
@pytest.mark.parametrize("same_place", [False, True])
async def test_known_origin_does_not_certify_a_different_candidate_location(same_place):
    body = "林娜在配种站打电话给校内的陈屿。"
    candidate_location = "配种站" if same_place else "学校"
    fact = candidate(body, characters=[{"name": "林娜"}, {"name": "陈屿"}], events=[{
        "summary": "林娜给陈屿打电话", "actor": "林娜", "participants": ["林娜", "陈屿"],
        "location": candidate_location, "evidence": body, "narrative_frame": "current", "type": "社交"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            properties = kwargs["format"]["properties"]
            if "event_parties" in properties:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n,
                    "role": "executor" if n == "林娜" else "interlocutor", "source_line": 1,
                    "reason": "源实际来电者与接听者"} for n in q["people"]]} for q in payload["queries"]]}, LlmUsage()
            if "event_origins" in properties:
                assert all("location" not in q for q in payload["queries"])
                return {"event_origins": [{"id": q["id"], "location_known": True, "actual_location": "配种站",
                    "source_line": 1, "reason": "源明确来电者在配种站，校内是对端"} for q in payload["queries"]]}, LlmUsage()
            if "location_matches" in properties:
                return {"location_matches": [{"id": q["id"], "relation": "same_place" if same_place else "different_or_unknown",
                    "reason": "两个端点的物理地点分别比较"} for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "single_actor", "reason": "模拟仅核存在而不核位置取值"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).events[0].location == "配种站"
    assert fact.events[0].location == candidate_location


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", [False, True])
async def test_subject_reference_occurrence_does_not_certify_current_body(recorded):
    body = ('林宁拿起昨天下午的病房照片。\n那个人站在病房门口。' if recorded else
        '林宁走到病房门口。\n那个人站在病房门口。')
    name = "那个人（第1章未实名）"
    fact = candidate(body, present_characters=[name], local_participants=[{
        "name": name, "presence_evidence": body.splitlines()[1], "presence_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "presence_contexts" in kwargs["format"]["properties"]:
                assert all("narrative_frame" not in q and "claim" not in q for q in payload["queries"])
                return {"presence_contexts": [{"id": q["id"], "context": "recorded_content" if recorded else "current_entity",
                    "source_line": 2, "reason": "分句人物来自照片而非当前肉身" if recorded else "原文当前现场人"}
                    for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 2,
                "category": "other", "reason": "模拟只看站门口孤句误判当前"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).present_characters) == (not recorded)
    assert fact.local_participants[0].presence_frame == "current"


@pytest.mark.asyncio
@pytest.mark.parametrize("interacts", [False, True])
async def test_name_discussed_in_document_is_not_an_actual_event_party(interacts):
    body = "林宁向周航询问账目的来历。" if interacts else "林宁读着账页，认出上面写的是周航的外号。"
    fact = candidate(body, characters=[{"name": "林宁"}, {"name": "周航"}], events=[{
        "summary": "林宁向周航询问账目" if interacts else "林宁认出周航的外号", "type": "其他",
        "actor": "林宁", "participants": ["林宁", "周航"], "evidence": body, "narrative_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "event_parties" in kwargs["format"]["properties"]:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": name,
                    "role": "executor" if name == "林宁" else "interlocutor" if interacts else "topic_only",
                    "source_line": 1, "reason": "实际交流对端与被读到名字分别判断"} for name in q["people"]]}
                    for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "single_actor", "reason": "模拟把相关人物都当参与者"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert project_semantic_fact(fact).events[0].participants == (["林宁", "周航"] if interacts else ["林宁"])
    assert fact.events[0].participants == ["林宁", "周航"]


@pytest.mark.asyncio
@pytest.mark.parametrize("drank", [False, True])
async def test_empty_cup_does_not_supply_a_persons_unrecorded_past_drinking_action(drank):
    body = "昨晚老人喝完纸杯里的汤。如今窗台纸杯已经空了。" if drank else "如今窗台纸杯已经空了。老人站在门口。"
    fact = candidate(body, item_events=[{"item_name": "纸杯", "item_type": "容器", "action": "使用", "actor": "老人",
        "description": "窗台的空纸杯，老人过去用它喝汤（本章只是看到，未再次使用）。"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "item_source_actions" in kwargs["format"]["properties"]:
                return {"item_source_actions": [{"id": row["id"],
                    "actions": ["昨晚老人喝完杯内汤"] if drank else [], "source_line": 1 if drank else None,
                    "reason": "有明确旧动作" if drank else "空杯不能确定使用者"} for row in payload["queries"]]}, LlmUsage()
            if "item_actions" in kwargs["format"]["properties"]:
                return {"item_actions": [{"id": c["id"], "full_action_supported": drank,
                    "source_line": 1, "reason": "源明确昨晚喝完" if drank else "杯空不证明老人喝过"}
                    for c in payload["claims"]]}, LlmUsage()
            if "item_sources" in kwargs["format"]["properties"]:
                return {"item_sources": [{"id": c["id"], "source_frame": "flashback", "description_keeps_source": True,
                    "source_line": 1, "reason": "模拟只核已保过去限定，不核旧动作真假"}for c in payload["claims"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "other", "reason": "模拟物存在就整条通过"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    assert bool(project_semantic_fact(fact).item_events) == drank
    assert "老人过去用它喝汤" in fact.item_events[0].description


@pytest.mark.asyncio
@pytest.mark.parametrize("arrived", [False, True])
async def test_direction_destination_is_not_current_scene_or_visit(arrived):
    body = "沈宁到了桥尾，站在栏杆旁。" if arrived else "沈宁踩着桥面的人行道，往桥尾走去。"
    fact = candidate(body, characters=[{"name": "沈宁", "location_observations": [{
        "location": "桥尾", "evidence": body, "narrative_frame": "current"}]}],
        scene_contexts=[{"location": "桥尾", "location_evidence": body, "narrative_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"])
            if "place_contexts" in kwargs["format"]["properties"]:
                return {"place_contexts": [{"id": q["id"], "basis": "actual_position" if arrived else "destination_or_direction",
                    "source_line": 1, "reason": "到达与朝向明确区分"} for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "other", "reason": "模拟看到桥尾字串就通过"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert review_complete(fact)
    view = project_semantic_fact(fact)
    assert bool(view.scene_contexts) == arrived
    assert bool(view.characters[0].location_observations) == arrived
    assert fact.scene_contexts[0].location == "桥尾"


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["presence_contexts", "event_parties", "item_source_actions", "item_actions", "place_contexts", "location_matches"])
async def test_new_source_binding_missing_id_stays_unreviewed(stage):
    body = "林娜在车里给陈屿打电话，喝了一杯汤。"
    if stage == "presence_contexts":
        fact = candidate(body, present_characters=["林娜"], characters=[{"name": "林娜", "presence_frame": "current", "presence_evidence": body}])
    elif stage in {"item_source_actions", "item_actions"}:
        fact = candidate(body, item_events=[{"item_name": "汤", "item_type": "食物", "action": "使用", "actor": "林娜", "description": "林娜喝了汤"}])
    elif stage == "place_contexts":
        fact = candidate(body, scene_contexts=[{"location": "车里", "location_evidence": body, "narrative_frame": "current"}])
    else:
        fact = candidate(body, characters=[{"name": "林娜"}, {"name": "陈屿"}], events=[{"summary": "林娜给陈屿打电话",
            "actor": "林娜", "participants": ["林娜", "陈屿"], "location": "轿车内", "evidence": body, "type": "社交", "narrative_frame": "current"}])

    class Verifier:
        async def generate(self, **kwargs):
            payload = json.loads(kwargs["prompt"]); props = kwargs["format"]["properties"]
            if stage in props:
                return {stage: []}, LlmUsage()
            if "item_source_actions" in props:
                return {"item_source_actions": [{"id": row["id"], "actions": ["林娜在车里喝了一杯汤"],
                    "source_line": 1, "reason": "仅测试完整动作支持的后继协议缺失"} for row in payload["queries"]]}, LlmUsage()
            if "event_parties" in props:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n, "role": "executor" if n == "林娜" else "interlocutor",
                    "source_line": 1, "reason": "源真实交流"} for n in q["people"]]} for q in payload["queries"]]}, LlmUsage()
            if "event_origins" in props:
                return {"event_origins": [{"id": q["id"], "location_known": True, "actual_location": "车里",
                    "source_line": 1, "reason": "源真正actor在车里"} for q in payload["queries"]]}, LlmUsage()
            return {"decisions": [{"id": c["id"], "verdict": "supported", "support_line": 1,
                "category": "other", "reason": "不可用基本支持填二级缺失"} for c in payload["claims"]]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert not review_complete(fact)
    assert any(r.verdict == "not_reviewed" for r in fact.semantic_reviews or [])


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement_supported", [False, True])
async def test_clear_bridge_position_is_recovered_without_certifying_the_old_destination(replacement_supported):
    body = "沈宁踩着桥面人行道，往桥尾走去。"
    fact = candidate(body, scene_contexts=[{"location": "桥尾", "location_evidence": body, "narrative_frame": "current"}])

    class Verifier:
        alternate_seen = False
        async def generate(self, **kwargs):
            p = json.loads(kwargs["prompt"])
            if "place_contexts" in kwargs["format"]["properties"]:
                return {"place_contexts": [{"id": q["id"], "basis": "destination_or_direction" if q["location"] == "桥尾" else "actual_position",
                    "source_line": 1, "actual_location": "桥面人行道" if q["location"] == "桥尾" else None,
                    "actual_location_line": 1 if q["location"] == "桥尾" else None, "reason": "源有实际桥面，目标桥尾未达"}
                    for q in p["queries"]]}, LlmUsage()
            decisions = []
            for c in p["claims"]:
                alternate = c["kind"] == "scene" and "桥面人行道" in c["claim"]
                if alternate:
                    self.alternate_seen = True
                    assert p["scene_projection_context"]["original_snapshot"]["location"] == "桥尾"
                decisions.append({"id": c["id"], "verdict": "rejected" if alternate and not replacement_supported else "supported",
                    "support_line": 1, "category": "other", "reason": "源位置新提案必须独立核对"})
            return {"decisions": decisions}, LlmUsage()

    v = Verifier();await review_source_support(fact, body, v)
    assert v.alternate_seen
    assert review_complete(fact)
    view = project_semantic_fact(fact)
    assert bool(view.scene_contexts) == replacement_supported
    if replacement_supported:
        assert view.scene_contexts[0].location == "桥面人行道"
        assert project_semantic_fact(view).scene_contexts[0].location == "桥面人行道"
    assert fact.scene_contexts[0].location == "桥尾"


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement_verdict", ["rejected", "disconnect"])
async def test_removing_bad_location_cannot_make_an_unchecked_action_true(replacement_verdict):
    body = "林娜给陈屿打电话。"
    fact = candidate(body, characters=[{"name": "林娜"}, {"name": "陈屿"}], events=[{
        "summary": "林娜给陈屿打电话", "actor": "林娜", "participants": ["林娜", "陈屿"],
        "evidence": body, "location": "陈屿家", "type": "社交", "narrative_frame": "current"}])

    class Verifier:
        alternate = False
        async def generate(self, **kwargs):
            p = json.loads(kwargs["prompt"])
            if "event_parties" in kwargs["format"]["properties"]:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n,
                    "role": "executor" if n == "林娜" else "interlocutor", "source_line": 1, "reason": "实际通话"}
                    for n in q["people"]]} for q in p["queries"]]}, LlmUsage()
            if "event_origins" in kwargs["format"]["properties"]:
                return {"event_origins": [{"id": q["id"], "location_known": False, "actual_location": None,
                    "source_line": None, "reason": "源没位置"} for q in p["queries"]]}, LlmUsage()
            alternate = any(c["kind"] == "event" and not json.loads(c["target"])["location"] for c in p["claims"])
            if alternate:
                self.alternate = True
                if replacement_verdict == "disconnect":raise RuntimeError("newclaimreview unavailable")
            return {"decisions": [{"id": c["id"], "verdict": "rejected" if alternate else "supported",
                "support_line": 1, "category": "single_actor", "reason": "新候选没有通过不继承旧证"} for c in p["claims"]]}, LlmUsage()

    v = Verifier();await review_source_support(fact, body, v)
    assert v.alternate and review_complete(fact)
    assert not project_semantic_fact(fact).events
    assert fact.events[0].location == "陈屿家"


@pytest.mark.asyncio
async def test_wrong_corrected_remote_place_can_recover_source_action_with_unknown_place():
    body = "林娜给陈屿打电话，陈屿在学校。"
    fact = candidate(body, characters=[{"name": "林娜"}, {"name": "陈屿"}], events=[{
        "summary": "林娜给陈屿打电话", "actor": "林娜", "participants": ["林娜", "陈屿"],
        "location": "校长室", "evidence": body, "narrative_frame": "current", "type": "社交"}])

    class Verifier:
        summaries = []
        async def generate(self, **kwargs):
            p = json.loads(kwargs["prompt"]);props=kwargs["format"]["properties"]
            if "event_parties" in props:
                return {"event_parties": [{"id": q["id"], "roles": [{"person": n, "role": "executor" if n == "林娜" else "interlocutor",
                    "source_line": 1, "reason": "源真实通话"} for n in q["people"]]} for q in p["queries"]]}, LlmUsage()
            if "event_origins" in props:
                return {"event_origins": [{"id": q["id"], "location_known": True, "actual_location": "学校",
                    "source_line": 1, "reason": "故意错误采用接听者学校"} for q in p["queries"]]}, LlmUsage()
            if "location_matches" in props:
                return {"location_matches": [{"id": q["id"], "relation": "candidate_more_specific", "reason": "校长室无源"} for q in p["queries"]]}, LlmUsage()
            ds=[]
            for c in p["claims"]:
                location=json.loads(c["target"])["location"]
                self.summaries.append(location)
                ds.append({"id":c["id"],"verdict":"rejected" if location == "学校" else "supported",
                    "support_line":1,"category":"single_actor","reason":"原文不给来电者位置，只有动作为真"})
            return {"decisions":ds}, LlmUsage()

    v=Verifier();await review_source_support(fact,body,v)
    assert review_complete(fact)
    assert v.summaries == ["校长室", "学校", ""]
    assert project_semantic_fact(fact).events[0].location is None
    assert fact.events[0].location == "校长室"
