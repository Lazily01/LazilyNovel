"""Whole-scene candidates preserve source order, missing values and paid data."""
import copy
import json

import pytest

from src.extraction.diagnostics import new_trace, recording
from src.extraction.scene_context_review import review_scene_contexts
from src.infra.llm_client import LlmUsage, LLMOutputTruncatedError
from src.models.chapter_fact import ChapterFact


class SceneReader:
    max_output_tokens = 16384

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    async def generate(self, **request):
        self.calls.append(request)
        if self.error:
            raise self.error
        return self.response, LlmUsage(prompt_tokens=17, completion_tokens=13, total_tokens=30)


def snapshot(observed, *, scene_id=0, frame="current", time="", time_line=None,
             basis="none", location="", location_line=None, environment="", environment_line=None):
    return {"scene_id": scene_id, "narrative_frame": frame, "observation_line": observed,
            "time": time, "time_evidence_line": time_line, "time_basis": basis,
            "location": location, "location_evidence_line": location_line,
            "environment": environment, "environment_evidence_line": environment_line}


def source_range(start, end, *, scene_id=0, frame="current"):
    return {"start_line": start, "end_line": end, "scene_id": scene_id, "narrative_frame": frame}


def initial(body):
    return ChapterFact(novel_id="qa", chapter_id=1, scene_contexts=[{
        "narrative_frame": "current", "environment": "灯光昏黄", "environment_evidence": body,
    }])


@pytest.mark.asyncio
async def test_one_unit_can_contain_current_viewing_and_a_recorded_old_scene():
    body = '宁安正在翻看照片，照片上的旧屋在下雨。'
    reader = SceneReader({'scene_contexts': [snapshot(1, scene_id=1, frame='flashback',
        location='旧屋', location_line=1, environment='下雨', environment_line=1)],
        'source_ranges': [source_range(1, 1, scene_id=None)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.range_conflicts
    assert result.candidate_scenes[0].narrative_frame == 'flashback'
    assert result.candidate_scenes[0].environment == '下雨'
    assert result.review_needed  # Domain proposal still requires independent support.


@pytest.mark.asyncio
@pytest.mark.parametrize("frame", ["flashback", "reported", "dream", "planned"])
async def test_embedded_layer_may_redeclare_a_unit_the_outer_range_owns(frame):
    body = "他坐在靠窗的桌前，想起十年前也坐在了这里。跑堂过来问他要什么。"
    reader = SceneReader({"scene_contexts": [
        snapshot(1, scene_id=1, environment="靠窗的桌前", environment_line=1),
        snapshot(1, scene_id=2, frame=frame, location="老屋", location_line=1),
        snapshot(2, scene_id=3, environment="跑堂过来问他要什么", environment_line=2),
    ], "source_ranges": [source_range(1, 1, scene_id=1), source_range(1, 1, scene_id=2, frame=frame),
                         source_range(2, 2, scene_id=3)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete and result.review_needed
    assert len(reader.calls) == 1  # Legal shape: no protocol repair call.
    # The outer range owns the repeated unit, so the embedded claim still has to
    # pass the independent frame review instead of being trusted by its range.
    assert result.range_conflicts
    assert [scene.narrative_frame for scene in result.candidate_scenes] == ["current", frame, "current"]


@pytest.mark.asyncio
async def test_later_darkness_is_a_whole_snapshot_without_inventing_time():
    body = "她走进卧室。灯光昏黄。她按下开关，卧室里一片黑暗。"
    fact = initial(body)
    before = fact.model_dump()
    reader = SceneReader({"scene_contexts": [
        snapshot(2, location="卧室", location_line=1, environment="灯光昏黄", environment_line=2),
        snapshot(3, location="卧室", location_line=1, environment="一片黑暗", environment_line=3),
    ], "source_ranges": [source_range(1, 3)]})

    result = await review_scene_contexts(fact, body, reader)

    assert result.complete and result.review_needed
    assert result.reason == "candidate_requires_independent_source_support"
    assert [scene.environment for scene in result.candidate_scenes] == ["灯光昏黄", "一片黑暗"]
    assert result.candidate_scenes[-1].location == "卧室"
    assert all(not scene.time and not scene.time_evidence for scene in result.candidate_scenes)
    assert fact.model_dump() == before
    assert result.observation_lines == [2, 3]


@pytest.mark.asyncio
async def test_flicker_relit_and_final_extinction_keep_all_source_changes():
    body = "她站在走廊。头上的白灯闪了一下，随即熄灭。过了片刻，灯又亮了。最终，上方的灯灭了，走廊陷入黑暗。"
    reader = SceneReader({"scene_contexts": [
        snapshot(2, location="走廊", location_line=1, environment="随即熄灭", environment_line=2),
        snapshot(3, location="走廊", location_line=1, time="片刻", time_line=3, basis="relative",
                 environment="灯又亮了", environment_line=3),
        snapshot(4, location="走廊", location_line=1, environment="走廊陷入黑暗", environment_line=4),
    ], "source_ranges": [source_range(1, 4)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    assert [scene.environment for scene in result.candidate_scenes] == ["随即熄灭", "灯又亮了", "走廊陷入黑暗"]
    assert [scene.time for scene in result.candidate_scenes] == ["", "片刻", ""]


@pytest.mark.asyncio
async def test_departure_changes_scene_and_does_not_borrow_earlier_room_fields():
    body = "傍晚，她坐在卧室里。灯光昏黄。她走出卧室，来到院子。雨点落在院子的石板上。"
    reader = SceneReader({"scene_contexts": [
        snapshot(2, time="傍晚", time_line=1, basis="narrative", location="卧室", location_line=1,
                 environment="灯光昏黄", environment_line=2),
        snapshot(4, scene_id=1, location="院子", location_line=3,
                 environment="雨点落在院子的石板上", environment_line=4),
    ], "source_ranges": [source_range(1, 2), source_range(3, 4, scene_id=1)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    ending = result.candidate_scenes[-1]
    assert ending.location == "院子"
    assert ending.location_evidence == "她走出卧室，来到院子。"
    assert ending.time == ""
    assert ending.environment == "雨点落在院子的石板上"


@pytest.mark.asyncio
async def test_recalled_and_planned_times_remain_separate_from_last_current_scene():
    body = "她坐在客厅。她想起十年前的午夜，旧屋里下着雨。回到眼前，客厅的灯已经熄灭。她打算明天七点去车站。"
    reader = SceneReader({"scene_contexts": [
        snapshot(1, location="客厅", location_line=1),
        snapshot(2, scene_id=1, frame="flashback", time="午夜", time_line=2, basis="narrative",
                 location="旧屋", location_line=2, environment="下着雨", environment_line=2),
        snapshot(3, location="客厅", location_line=1, environment="灯已经熄灭", environment_line=3),
        snapshot(4, scene_id=2, frame="planned", time="明天七点", time_line=4, basis="narrative",
                 location="车站", location_line=4),
    ], "source_ranges": [source_range(1, 1), source_range(2, 2, scene_id=1, frame="flashback"),
                          source_range(3, 3), source_range(4, 4, scene_id=2, frame="planned")]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    current = [scene for scene in result.candidate_scenes if scene.narrative_frame == "current"]
    assert current[-1].environment == "灯已经熄灭"
    assert current[-1].time == ""
    assert [scene.narrative_frame for scene in result.candidate_scenes] == ["current", "flashback", "current", "planned"]


@pytest.mark.asyncio
async def test_declared_flashback_time_cannot_be_attached_to_current_room():
    body = "她坐在客厅。她想起十年前的午夜。客厅的灯熄灭了。"
    fact = initial(body)
    before = fact.model_dump()
    reader = SceneReader({"scene_contexts": [
        snapshot(3, time="午夜", time_line=2, basis="narrative", location="客厅", location_line=1,
                 environment="灯熄灭了", environment_line=3),
    ], "source_ranges": [source_range(1, 1), source_range(2, 2, scene_id=None, frame="flashback"), source_range(3, 3)]})

    result = await review_scene_contexts(fact, body, reader)

    assert result.complete and result.range_conflicts
    assert fact.model_dump() == before
    from src.extraction.semantic_review import review_source_support, project_semantic_fact
    fact.scene_contexts = result.candidate_scenes
    fact.source_review_complete = True

    class Verifier:
        async def generate(self, **kwargs):
            claims = json.loads(kwargs['prompt'])['claims']
            return {'decisions': [{'id': c['id'], 'verdict': 'rejected' if c['kind'] in ('scene', 'time') else 'supported',
                'reason': '午夜属于十年前回忆，不能与当前客厅灯灭拼成同一快照',
                'support_line': 2 if c['kind'] == 'time' else 3,
                'category': 'reference_time' if c['kind'] == 'time' else 'ambient' if c['kind'] == 'environment' else 'other'}
                for c in claims]}, LlmUsage()

    await review_source_support(fact, body, Verifier())
    assert project_semantic_fact(fact).scene_contexts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [None, "{}", [], {}, {"scene_contexts": []},
                                     {"scene_contexts": None, "source_ranges": []}])
async def test_bad_or_empty_protocol_preserves_paid_initial_and_records_response(response):
    body = "灯光昏黄。她按下开关，室内一片黑暗。"
    fact = initial(body)
    before = fact.model_dump()
    trace = new_trace("qa", 1, body, "test")
    with recording(trace):
        result = await review_scene_contexts(fact, body, SceneReader(response))

    assert not result.complete and result.review_needed
    assert result.candidate_scenes is None
    assert result.usage.total_tokens == 60
    assert fact.model_dump() == before
    assert any(stage["stage"] == "scene_coverage.result" for stage in trace["stages"])
    assert json.loads(json.dumps(trace, ensure_ascii=False)) == trace


@pytest.mark.asyncio
@pytest.mark.parametrize("ranges", [[source_range(1, 1)], [source_range(2, 2)],
                                   [source_range(1, 1), source_range(1, 2)]])
async def test_missing_tail_gap_or_overlap_is_not_a_complete_review(ranges):
    body = "灯光昏黄。最后室内一片黑暗。"
    reader = SceneReader({"scene_contexts": [snapshot(1, environment="灯光昏黄", environment_line=1)],
                          "source_ranges": ranges})

    result = await review_scene_contexts(initial(body), body, reader)

    assert not result.complete
    assert result.candidate_scenes is None


@pytest.mark.asyncio
@pytest.mark.parametrize("ranges", [
    [source_range(1, 1), source_range(1, 1, scene_id=1, frame="current")],
    [source_range(1, 1), source_range(1, 2, scene_id=1, frame="flashback")],
    [source_range(1, 1, scene_id=2, frame="flashback"), source_range(1, 2)],
    [source_range(1, 2, scene_id=1, frame="flashback"), source_range(1, 1, scene_id=1, frame="flashback")],
    [source_range(1, 1), source_range(1, 1, scene_id=9, frame="current")],
    [source_range(1, 1), source_range(1, 1, scene_id=1, frame="unknown")],
])
async def test_only_an_embedded_layer_inside_the_outer_range_may_repeat_units(ranges):
    body = "灯光昏黄。最后室内一片黑暗。"
    reader = SceneReader({"scene_contexts": [snapshot(1, environment="灯光昏黄", environment_line=1)],
                          "source_ranges": ranges})

    result = await review_scene_contexts(initial(body), body, reader)

    assert not result.complete and result.candidate_scenes is None


@pytest.mark.asyncio
async def test_single_long_paragraph_is_not_truncated_and_tail_uses_exact_unit():
    body = "她在室内坐着。" + "她翻了一页。" * 1200 + "最后，室内一片黑暗。"
    reader = SceneReader({"scene_contexts": [snapshot(1202, environment="室内一片黑暗", environment_line=1202)],
                          "source_ranges": [source_range(1, 1202)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    request = json.loads(reader.calls[0]["prompt"])
    assert len(request["source_lines"]) == 1202
    assert request["source_lines"][-1] == {"line": 1202, "text": "最后，室内一片黑暗。"}
    assert result.candidate_scenes[-1].environment_evidence == "最后，室内一片黑暗。"
    assert reader.calls[0]["max_tokens"] <= reader.max_output_tokens


@pytest.mark.asyncio
@pytest.mark.parametrize("body,time,basis", [
    ("两小时后，窗外开始下雨。", "两小时后", "relative"),
    ("十分钟后，窗外开始下雨。", "十分钟后", "relative"),
    ("她看了一眼手机，屏幕显示03:17。", "03:17", "live_clock"),
    ("她看了一眼手机，屏幕显示03：17。", "03：17", "live_clock"),
    ("挂钟停在03:17而她的手机显示04:05。", "04:05", "live_clock"),
    ("挂钟坏了但她的手机显示03:17。", "03:17", "live_clock"),
])
async def test_relative_time_and_live_phone_keep_the_sources_precision(body, time, basis):
    reader = SceneReader({"scene_contexts": [snapshot(1, time=time, time_line=1, basis=basis)],
                          "source_ranges": [source_range(1, 1)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    assert result.candidate_scenes[0].time == time
    assert result.candidate_scenes[0].time_evidence == body


@pytest.mark.asyncio
@pytest.mark.parametrize("body,basis", [("挂钟停在03:17。", "object_clock"),
                                      ("已经停摆的挂钟指着03:17。", "live_clock")])
async def test_stopped_clock_is_not_promoted_to_current_time(body, basis):
    fact = initial(body)
    before = fact.model_dump()
    reader = SceneReader({"scene_contexts": [snapshot(1, time="03:17", time_line=1, basis=basis)],
                          "source_ranges": [source_range(1, 1)]})

    result = await review_scene_contexts(fact, body, reader)

    assert result.complete and result.candidate_scenes == []
    assert len(result.removed_fields) == 1 and result.removed_fields[0]["dimension"] == "time"
    assert fact.model_dump() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("body,time", [
    ("他摸到手机，屏幕上有一条未读短信，林悦发的，时间显示二十一点五十八分。", "二十一点五十八分"),
    ("手机里那条消息的发送时间是03:17。", "03:17"),
    ("手机的通话记录显示03:17有个未接来电。", "03:17"),
])
async def test_message_or_call_record_time_is_not_live_scene_clock(body, time):
    reader = SceneReader({"scene_contexts": [snapshot(1, time=time, time_line=1, basis="live_clock")],
                          "source_ranges": [source_range(1, 1)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.candidate_scenes == []
    assert any(row["dimension"] == "time" for row in result.removed_fields)


@pytest.mark.asyncio
async def test_message_record_does_not_disqualify_separate_current_phone_clock():
    body = "她读完03:17的消息，又看了眼手机当前时间04:05。"
    reader = SceneReader({"scene_contexts": [snapshot(1, time="04:05", time_line=1, basis="live_clock")],
                          "source_ranges": [source_range(1, 1)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.candidate_scenes[0].time == "04:05"


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["你还有五十五分钟", "还剩3小时", "剩余两天"])
async def test_deadline_remaining_duration_is_not_current_scene_time(value):
    body = f"老人说：‘{value}。’"
    reader = SceneReader({"scene_contexts": [snapshot(1, time=value, time_line=1, basis="relative")],
                          "source_ranges": [source_range(1, 1)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.candidate_scenes == []
    assert result.removed_fields[0]["reason"] == "remaining_deadline_is_not_scene_time"


@pytest.mark.asyncio
async def test_explicit_environment_without_a_time_stays_without_a_time():
    body = "屋里没有开灯。"
    reader = SceneReader({"scene_contexts": [snapshot(1, environment="没有开灯", environment_line=1)],
                          "source_ranges": [source_range(1, 1)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    assert result.candidate_scenes[0].time == ""
    assert result.candidate_scenes[0].location == ""


@pytest.mark.asyncio
async def test_no_setting_can_complete_with_an_empty_candidate_without_mutation():
    body = "她点了点头。"
    fact = initial(body)
    before = fact.model_dump()
    reader = SceneReader({"scene_contexts": [], "source_ranges": [source_range(1, 1, scene_id=None)]})

    result = await review_scene_contexts(fact, body, reader)

    assert result.complete and result.candidate_scenes == []
    assert fact.model_dump() == before


@pytest.mark.asyncio
async def test_empty_source_does_not_make_a_paid_call():
    reader = SceneReader()

    result = await review_scene_contexts(ChapterFact(novel_id="qa", chapter_id=1), " \n", reader)

    assert result.complete and result.candidate_scenes == []
    assert result.usage.total_tokens == 0
    assert not reader.calls


@pytest.mark.asyncio
async def test_truncation_preserves_initial_and_both_failed_usage_with_one_repair_only():
    body = "灯光昏黄。室内一片黑暗。"
    error = LLMOutputTruncatedError("limited")
    error.usage = LlmUsage(prompt_tokens=41, completion_tokens=59, total_tokens=100)
    reader = SceneReader(error=error)
    fact = initial(body)
    before = fact.model_dump()

    result = await review_scene_contexts(fact, body, reader)

    assert not result.complete and result.review_needed
    assert result.candidate_scenes is None
    assert result.reason == "LLMOutputTruncatedError"
    assert result.usage.total_tokens == 200
    assert len(reader.calls) == 2
    assert fact.model_dump() == before


@pytest.mark.asyncio
async def test_declared_later_action_cannot_reposition_an_earlier_environment():
    body = "灯光昏黄。她转过身。灯灭了。"
    reader = SceneReader({"scene_contexts": [snapshot(3, environment="灯光昏黄", environment_line=1)],
                          "source_ranges": [source_range(1, 3)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    assert result.observation_lines == [1]
    assert result.candidate_scenes[0].environment_evidence == "灯光昏黄。"


@pytest.mark.asyncio
async def test_cross_range_environment_is_pending_whole_scene_review_and_rewriting_stays_filtered():
    body = "室内灯光昏黄。她走到院子。雨落在石板上。"
    response = {"scene_contexts": [
        snapshot(1, environment="灯光昏黄", environment_line=1),
        snapshot(3, scene_id=1, location="院子", location_line=2, environment="雨落在石板上", environment_line=3),
    ], "source_ranges": [source_range(1, 1), source_range(2, 3, scene_id=1)]}
    cross_room = copy.deepcopy(response)
    cross_room["scene_contexts"][1]["environment"] = "灯光昏黄"
    cross_room["scene_contexts"][1]["environment_evidence_line"] = 1
    rewritten = copy.deepcopy(response)
    rewritten["scene_contexts"][1]["environment"] = "漆黑而又下着雨"
    result = await review_scene_contexts(initial(body), body, SceneReader(cross_room))
    assert result.complete and result.review_needed
    assert result.range_conflicts[0]["dimension"] == "environment"
    result = await review_scene_contexts(initial(body), body, SceneReader(rewritten))
    assert result.complete
    assert result.candidate_scenes[-1].location == "院子"
    assert result.candidate_scenes[-1].environment == ""
    assert result.removed_fields[0]["dimension"] == "environment"


@pytest.mark.asyncio
async def test_snapshot_order_is_computed_from_verified_source_lines():
    body = "灯光昏黄。室内一片黑暗。"
    reader = SceneReader({"scene_contexts": [
        snapshot(2, environment="一片黑暗", environment_line=2),
        snapshot(1, environment="灯光昏黄", environment_line=1),
    ], "source_ranges": [source_range(1, 2)]})

    result = await review_scene_contexts(initial(body), body, reader)

    assert result.complete
    assert result.observation_lines == [1, 2]
    assert [scene.environment for scene in result.candidate_scenes] == ["灯光昏黄", "一片黑暗"]


class RepairReader(SceneReader):
    def __init__(self, responses):
        super().__init__()
        self.responses = iter(responses)

    async def generate(self, **request):
        self.calls.append(request)
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return result, LlmUsage(prompt_tokens=17, completion_tokens=13, total_tokens=30)


@pytest.mark.asyncio
async def test_parent_place_quote_can_survive_provider_splitting_light_changes_into_new_ids():
    body = "她进入房间。灯亮着。她翻了一页。灯光变暗。黑暗中响起脚步声。"
    bad = {"scene_contexts": [
        snapshot(3, location="房间", location_line=1, environment="灯亮着", environment_line=2),
        snapshot(4, scene_id=1, location="房间", location_line=1, environment="灯光变暗", environment_line=4),
        snapshot(5, scene_id=2, location="房间", location_line=1, environment="黑暗中", environment_line=5),
    ], "source_ranges": [source_range(1, 3), source_range(4, 4, scene_id=1), source_range(5, 5, scene_id=2)]}
    repaired = {"scene_contexts": [
        snapshot(2, location="房间", location_line=1, environment="灯亮着", environment_line=2),
        snapshot(4, location="房间", location_line=1, environment="灯光变暗", environment_line=4),
        snapshot(5, location="房间", location_line=1, environment="黑暗中", environment_line=5),
    ], "source_ranges": [source_range(1, 5)]}
    for row in repaired["scene_contexts"]:
        row.pop("observation_line")
    reader = RepairReader([bad, repaired])
    fact = initial(body)
    before = fact.model_dump()
    trace = new_trace("qa", 1, body, "test")
    with recording(trace):
        result = await review_scene_contexts(fact, body, reader)

    assert result.complete
    assert result.observation_lines == [2, 4, 5]
    assert result.usage.total_tokens == 30 and len(reader.calls) == 1
    assert [scene.environment for scene in result.candidate_scenes] == ["灯亮着", "灯光变暗", "黑暗中"]
    assert fact.model_dump() == before
    properties = reader.calls[0]["format"]["properties"]["scene_contexts"]["items"]["properties"]
    assert "observation_line" not in properties
    assert {item["snapshot_index"] for item in result.carried_locations} == {1, 2}
    assert all(item["evidence_line"] == 1 and item["source_scene_id"] == 0 for item in result.carried_locations)
    assert result.review_needed
    assert len([stage for stage in trace["stages"] if stage["stage"] == "scene_coverage.result"]) == 1


@pytest.mark.asyncio
async def test_nonliteral_environment_gets_one_source_literal_recall_repair():
    body = "她进入房间。灯亮着。雨落在窗台上。"
    bad = {"scene_contexts": [snapshot(3, location="房间", location_line=1,
                    environment="灯亮着，雨落在窗台上", environment_line=3)], "source_ranges": [source_range(1, 3)]}
    good = {"scene_contexts": [
        snapshot(2, location="房间", location_line=1, environment="灯亮着", environment_line=2),
        snapshot(3, location="房间", location_line=1, environment="雨落在窗台上", environment_line=3),
    ], "source_ranges": [source_range(1, 3)]}
    reader = RepairReader([bad, good])
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.usage.total_tokens == 60 and len(reader.calls) == 2
    assert result.candidate_scenes[-1].environment == "雨落在窗台上"
    assert result.candidate_scenes[-1].location == "房间"
    assert result.observation_lines == [2, 3]
    assert not result.removed_fields
    assert '"evidence": "雨落在窗台上。"' in reader.calls[1]["prompt"]


@pytest.mark.asyncio
async def test_repair_failure_preserves_both_paid_responses_and_original_fact():
    body = "她想起午夜的旧屋。眼前的客厅一片黑暗。"
    bad = {"scene_contexts": [snapshot(2, time="午夜", time_line=1, basis="narrative",
                    environment="一片黑暗", environment_line=2)],
           "source_ranges": [source_range(1, 1, scene_id=None, frame="flashback")]}
    reader = RepairReader([bad, bad])
    fact = initial(body)
    before = fact.model_dump()
    result = await review_scene_contexts(fact, body, reader)
    assert not result.complete and result.candidate_scenes is None
    assert result.usage.total_tokens == 60 and len(reader.calls) == 2
    assert fact.model_dump() == before
    assert 'missing_source_tail' in reader.calls[1]["prompt"]
    assert '不得把不同实际场所/时层扩入同一范围、拼接引句或改成current' in reader.calls[1]["prompt"]


@pytest.mark.asyncio
async def test_failed_paid_repair_preserves_usage_from_initial_and_failed_calls():
    body = "灯亮着。"
    failed = LLMOutputTruncatedError("limited")
    failed.usage = LlmUsage(prompt_tokens=41, completion_tokens=59, total_tokens=100)
    reader = RepairReader([{}, failed])
    result = await review_scene_contexts(initial(body), body, reader)
    assert not result.complete and result.candidate_scenes is None
    assert result.usage.total_tokens == 130
    assert result.reason == "LLMOutputTruncatedError"
    assert len(reader.calls) == 2


@pytest.mark.asyncio
async def test_bad_shape_feedback_cannot_crash_on_invalid_ids_or_frames():
    body = "灯亮着。"
    bad = {"scene_contexts": [snapshot(1, scene_id=[], environment="灯亮着", environment_line=1)],
           "source_ranges": [source_range(1, 1, scene_id=[], frame=[])]}
    reader = RepairReader([bad, bad])
    result = await review_scene_contexts(initial(body), body, reader)
    assert not result.complete and result.usage.total_tokens == 60
    assert len(reader.calls) == 2


@pytest.mark.asyncio
async def test_action_times_are_filtered_while_location_wording_remains_a_semantic_candidate():
    body = "天快黑了，她站在门口。她背着他回到门口时，四周一片黑暗。她先是到了工厂。她又去找医生。"
    response = {"scene_contexts": [
        snapshot(1, time="天快黑了", time_line=1, basis="narrative", location="门口", location_line=1),
        snapshot(2, time="她背着他回到门口时", time_line=2, basis="relative", location="门口", location_line=2,
                 environment="一片黑暗", environment_line=2),
        snapshot(3, scene_id=1, time="她先是到了工厂", time_line=3, basis="relative", location="工厂", location_line=3),
        snapshot(4, scene_id=2, time="她又去找医生", time_line=4, basis="relative", location="医生那里", location_line=4),
    ], "source_ranges": [source_range(1, 2), source_range(3, 3, scene_id=1), source_range(4, 4, scene_id=2)]}
    reader = SceneReader(response)
    fact = initial(body)
    before = fact.model_dump()
    trace = new_trace("qa", 1, body, "test")
    with recording(trace):
        result = await review_scene_contexts(fact, body, reader)
    assert result.complete and result.review_needed
    assert len(reader.calls) == 1 and result.usage.total_tokens == 30
    assert len(result.candidate_scenes) == 4 and result.observation_lines == [1, 2, 3, 4]
    assert result.candidate_scenes[0].time == "天快黑了"
    assert result.candidate_scenes[1].environment == "一片黑暗"
    assert result.candidate_scenes[1].time == "" and result.candidate_scenes[1].time_evidence == ""
    assert result.candidate_scenes[2].location == "工厂" and result.candidate_scenes[2].time == ""
    assert len(result.removed_fields) == 3
    assert result.candidate_scenes[-1].location == "医生那里" and result.review_needed
    assert fact.model_dump() == before
    assert next(stage["data"] for stage in trace["stages"] if stage["stage"] == "scene_coverage.result") == response
    assert next(stage["data"] for stage in trace["stages"] if stage["stage"] == "scene_coverage.fields_removed") == result.removed_fields


@pytest.mark.asyncio
async def test_normalized_room_wording_is_kept_but_a_missing_raw_flashback_requires_repair():
    body = "她走进小屋。屋里灯亮着。她想起三天前在分局门口的谈话。屋里的灯光昏黄。她关了灯。黑暗中传来脚步声。"
    response = {"scene_contexts": [
        snapshot(2, location="小屋", location_line=2, environment="屋里灯亮着", environment_line=2),
        snapshot(4, location="小屋", location_line=2, environment="屋里的灯光昏黄", environment_line=4),
        snapshot(6, location="小屋", location_line=2, environment="黑暗中", environment_line=6),
    ], "source_ranges": [source_range(1, 2), source_range(3, 3, scene_id=1, frame="flashback"), source_range(4, 6)]}
    repaired = copy.deepcopy(response)
    repaired["scene_contexts"].append(snapshot(3, scene_id=1, frame="flashback", time="三天前", time_line=3,
                        basis="narrative", location="分局门口", location_line=3))
    reader = RepairReader([response, repaired])
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.usage.total_tokens == 60 and len(reader.calls) == 2
    assert "range_without_snapshot" in reader.calls[1]["prompt"]
    assert "她想起三天前在分局门口的谈话。" in reader.calls[1]["prompt"]
    assert not result.removed_fields
    current = [scene for scene in result.candidate_scenes if scene.narrative_frame == "current"]
    assert current[-1].environment == "黑暗中" and current[-1].location == "小屋"
    assert all(scene.time == "" for scene in current)
    recalled = [scene for scene in result.candidate_scenes if scene.narrative_frame == "flashback"]
    assert recalled[0].time == "三天前" and recalled[0].location == "分局门口"


@pytest.mark.asyncio
async def test_short_recollection_without_setting_keeps_frame_with_a_null_scene_id():
    body = "她进入房间。她想起一句旧话。屋里一片黑暗。"
    reader = SceneReader({"scene_contexts": [snapshot(3, location="房间", location_line=1,
                    environment="一片黑暗", environment_line=3)],
        "source_ranges": [source_range(1, 1), source_range(2, 2, scene_id=None, frame="flashback"), source_range(3, 3)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and len(reader.calls) == 1
    assert result.source_ranges[1]["scene_id"] is None
    assert result.source_ranges[1]["narrative_frame"] == "flashback"
    assert result.candidate_scenes[0].time == ""


@pytest.mark.asyncio
async def test_bad_literal_cannot_hide_a_structurally_cross_frame_reference():
    body = "她想起午夜的旧屋。眼前屋里一片黑暗。"
    reader = SceneReader({"scene_contexts": [snapshot(2, time="随便编造的时间", time_line=1, basis="relative",
                    environment="一片黑暗", environment_line=2)],
        "source_ranges": [source_range(1, 1, scene_id=None, frame="flashback"), source_range(2, 2)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.range_conflicts
    assert result.candidate_scenes[0].time == ''
    assert result.removed_fields and len(reader.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("basis", ["live_clock", "narrative"])
async def test_earlier_precise_phone_time_is_not_inherited_by_later_dark_lamp(basis):
    body = "她站在站台，白色日光灯照下来。手机显示三点十七分。天花板的灯管已经灭了，柱子上方黑乎乎的。"
    response = {"scene_contexts": [
        snapshot(2, time="三点十七分", time_line=2, basis=basis, location="站台", location_line=1,
                 environment="白色日光灯照下来", environment_line=1),
        snapshot(3, time="三点十七分", time_line=2, basis=basis, location="站台", location_line=1,
                 environment="天花板的灯管已经灭了，柱子上方黑乎乎的", environment_line=3),
    ], "source_ranges": [source_range(1, 3)]}
    result = await review_scene_contexts(initial(body), body, SceneReader(response))
    assert result.complete and result.review_needed
    assert result.candidate_scenes[0].time == "三点十七分"
    ending = result.candidate_scenes[-1]
    assert ending.time == "" and ending.time_evidence == ""
    assert ending.location == "站台"
    assert ending.environment == "天花板的灯管已经灭了，柱子上方黑乎乎的"
    assert "白色日光灯" not in ending.environment
    assert result.removed_fields[-1]["reason"] == "earlier_clock_not_later_snapshot_time"
    assert result.removed_fields[-1]["evidence_line"] == 2
    assert result.removed_fields[-1]["later_setting_line"] == 3
    assert response["scene_contexts"][-1]["time"] == "三点十七分"


@pytest.mark.asyncio
async def test_precise_clock_cannot_be_inherited_at_a_later_position_in_the_same_place():
    body = "手机显示03:17。她站在站台中央。后来她退到屏蔽门边。"
    reader = SceneReader({"scene_contexts": [snapshot(3, time="03:17", time_line=1, basis="live_clock",
                    location="屏蔽门边", location_line=3)], "source_ranges": [source_range(1, 3)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete
    assert result.candidate_scenes[0].time == "03:17"
    assert result.candidate_scenes[0].location == ""
    assert result.candidate_scenes[-1].time == ""
    assert result.candidate_scenes[-1].location == "屏蔽门边"
    assert result.candidate_scenes[-1].environment == ""


@pytest.mark.asyncio
async def test_explicit_coarse_night_period_can_continue_into_later_light_change():
    body = "夜里，她坐在房间。灯光昏黄。后来灯灭了，房间里一片黑暗。"
    reader = SceneReader({"scene_contexts": [snapshot(3, time="夜里", time_line=1, basis="narrative",
                    location="房间", location_line=1, environment="一片黑暗", environment_line=3)],
           "source_ranges": [source_range(1, 3)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete
    assert result.candidate_scenes[0].time == "夜里"
    assert result.candidate_scenes[0].environment == "一片黑暗"
    assert not result.removed_fields


@pytest.mark.asyncio
async def test_normalized_car_location_and_first_last_environment_survive_one_literal_repair():
    body = "黑色轿车停在桥边。她弯腰上了车。空调冷风扑过来，混着一股皮革味。雨点敲在车顶棚上。"
    bad = {"scene_contexts": [snapshot(4, location="黑色轿车内", location_line=2,
                    environment="空调冷风，皮革味，雨点敲在车顶棚上", environment_line=3)],
           "source_ranges": [source_range(1, 4)]}
    good = {"scene_contexts": [
        snapshot(3, location="黑色轿车内", location_line=2, environment="空调冷风扑过来，混着一股皮革味", environment_line=3),
        snapshot(4, location="黑色轿车内", location_line=2, environment="雨点敲在车顶棚上", environment_line=4),
    ], "source_ranges": [source_range(1, 4)]}
    reader = RepairReader([bad, good])
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.review_needed and len(reader.calls) == 2
    assert result.usage.total_tokens == 60
    assert all(scene.location == "黑色轿车内" and scene.location_evidence == "她弯腰上了车。"
               for scene in result.candidate_scenes)
    assert [scene.environment for scene in result.candidate_scenes] == ["空调冷风扑过来，混着一股皮革味", "雨点敲在车顶棚上"]
    assert result.candidate_scenes[-1].time == ""


@pytest.mark.asyncio
async def test_normalized_place_name_uses_exact_visit_quote_without_source_rewriting():
    body = "这是一家便利店。她走进店里。白炽灯嗡嗡响。"
    reader = SceneReader({"scene_contexts": [snapshot(3, location="便利店内", location_line=2,
                    environment="白炽灯嗡嗡响", environment_line=3)], "source_ranges": [source_range(1, 3)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.review_needed
    assert result.candidate_scenes[0].location == "便利店内"
    assert result.candidate_scenes[0].location_evidence == "她走进店里。"
    assert not result.removed_fields and len(reader.calls) == 1


@pytest.mark.asyncio
async def test_destination_location_candidate_still_cannot_enter_a_rejected_whole_scene_projection():
    from src.extraction.semantic_review import collect_claims, project_semantic_fact, MEMORY_CONTRACT_VERSION
    from src.models.chapter_fact import FactSemanticReview

    body = "她朝医院走去，还没到。雨还在下。"
    reader = SceneReader({"scene_contexts": [snapshot(2, location="医院内", location_line=1,
                    environment="雨还在下", environment_line=2)], "source_ranges": [source_range(1, 2)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.review_needed
    fact = ChapterFact(novel_id="qa", chapter_id=1, scene_contexts=result.candidate_scenes,
                       memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True)
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"],
        **{key: value for key, value in claim.items() if key != "id"},
        verdict="rejected" if claim["kind"] in {"scene", "location"} else "supported",
        reason="The source explicitly says the destination has not been reached")
        for claim in collect_claims(fact)]
    assert project_semantic_fact(fact).scene_contexts == []


@pytest.mark.asyncio
async def test_parent_place_carry_never_uses_a_flashback_or_a_future_quote():
    cases = [
        ("她想起旧房间。眼前灯光变暗。", [source_range(1, 1, scene_id=0, frame="flashback"), source_range(2, 2, scene_id=1)],
            [snapshot(2, scene_id=1, location="房间", location_line=1, environment="灯光变暗", environment_line=2)]),
        ("眼前灯光变暗。后来她进入另一房间。", [source_range(1, 1, scene_id=1), source_range(2, 2, scene_id=0)],
            [snapshot(1, scene_id=1, location="另一房间", location_line=2, environment="灯光变暗", environment_line=1)]),
    ]
    for body, ranges, rows in cases:
        result = await review_scene_contexts(initial(body), body, SceneReader({"scene_contexts": rows, "source_ranges": ranges}))
        assert not result.complete and result.candidate_scenes is None
        assert result.reason == "scene_range_has_no_snapshot"


@pytest.mark.asyncio
async def test_future_scene_location_cannot_fill_earlier_time_snapshot_when_all_ranges_are_covered():
    body = "当天晚上，她收到清单。两天后，她坐在客房里查看报告。"
    reader = SceneReader({"scene_contexts": [
        snapshot(1, scene_id=1, time="当天晚上", time_line=1, basis="relative", location="客房", location_line=2),
        snapshot(2, scene_id=2, time="两天后", time_line=2, basis="relative", location="客房", location_line=2),
    ], "source_ranges": [source_range(1, 1, scene_id=1), source_range(2, 2, scene_id=2)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete
    assert result.candidate_scenes[0].time == "当天晚上"
    assert result.candidate_scenes[0].location == ""
    assert result.candidate_scenes[1].location == "客房"
    assert any(row["dimension"] == "location" for row in result.removed_fields)


@pytest.mark.asyncio
async def test_later_static_place_definition_can_locate_an_explicit_current_entry():
    body = "十一点，宁安走进档案室。档案室在东楼的二层房间里。"
    reader = SceneReader({"scene_contexts": [
        snapshot(1, scene_id=1, time="十一点", time_line=1, basis="narrative", location="东楼", location_line=2),
        snapshot(2, scene_id=2, location="东楼", location_line=2),
    ], "source_ranges": [source_range(1, 1, scene_id=1), source_range(2, 2, scene_id=2)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.review_needed
    assert result.candidate_scenes[0].time == "十一点"
    assert result.candidate_scenes[0].location == "东楼"
    assert result.candidate_scenes[0].location_evidence == body.split("。")[0] + "。"


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["宁安没有走进档案室", "宁安打算进入档案室"])
async def test_static_definition_does_not_turn_denied_or_planned_entry_into_a_visit(entry):
    body = f"十一点，{entry}。档案室在东楼里。"
    reader = SceneReader({"scene_contexts": [
        snapshot(1, scene_id=1, time="十一点", time_line=1, basis="narrative", location="东楼", location_line=2),
        snapshot(2, scene_id=2, location="东楼", location_line=2),
    ], "source_ranges": [source_range(1, 1, scene_id=1), source_range(2, 2, scene_id=2)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.candidate_scenes[0].location == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_time", [None, ""])
async def test_unused_time_basis_is_normalized_without_creating_time(empty_time):
    body = "她走进工厂。窗边灯亮着。"
    response = {"scene_contexts": [snapshot(2, time=empty_time, basis="narrative",
                    location="工厂", location_line=1, environment="窗边灯亮着", environment_line=2)],
                "source_ranges": [source_range(1, 2)]}
    reader = SceneReader(response)
    trace = new_trace("qa", 1, body, "test")
    with recording(trace):
        result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and len(reader.calls) == 1
    scene = result.candidate_scenes[0]
    assert scene.time == "" and scene.time_evidence == ""
    assert scene.location == "工厂" and scene.environment == "窗边灯亮着"
    normalized = next(item for item in trace["stages"] if item["stage"] == "scene_coverage.empty_time_basis_normalized")
    assert normalized["original_basis"] == "narrative" and normalized["normalized_basis"] == "none"
    assert response["scene_contexts"][0]["time_basis"] == "narrative"


@pytest.mark.asyncio
async def test_empty_time_with_a_real_source_reference_remains_an_invalid_protocol():
    body = "灯亮着。"
    response = {"scene_contexts": [snapshot(1, time="", time_line=1, basis="narrative",
                    environment="灯亮着", environment_line=1)], "source_ranges": [source_range(1, 1)]}
    result = await review_scene_contexts(initial(body), body, SceneReader(response))
    assert not result.complete and result.candidate_scenes is None
    assert result.reason == "empty_scene_dimension_has_source"


@pytest.mark.asyncio
@pytest.mark.parametrize("basis", ["made_up", None])
async def test_nonempty_time_with_invalid_basis_is_not_normalized_into_accepted_time(basis):
    body = "手机显示03:17。"
    response = {"scene_contexts": [snapshot(1, time="03:17", time_line=1, basis=basis)],
                "source_ranges": [source_range(1, 1)]}
    result = await review_scene_contexts(initial(body), body, SceneReader(response))
    assert not result.complete and result.candidate_scenes is None
    assert result.reason == "invalid_scene_time_basis"


@pytest.mark.asyncio
async def test_continuous_outdoor_mist_range_conflict_keeps_real_later_room_and_lamp_candidates():
    body = "她离开码头，沿海堤走去。雾在路灯之间游动。她看见镇口路牌。她上楼进了房间。她把台灯拉亮。"
    response = {"scene_contexts": [
        snapshot(1, location="码头附近", location_line=1),
        snapshot(3, scene_id=1, location="镇口", location_line=3, environment="雾在路灯之间游动", environment_line=2),
        snapshot(5, scene_id=2, location="楼上房间", location_line=4, environment="把台灯拉亮", environment_line=5),
    ], "source_ranges": [source_range(1, 2), source_range(3, 3, scene_id=1), source_range(4, 5, scene_id=2)]}
    reader = SceneReader(response)
    trace = new_trace("qa", 1, body, "test")
    with recording(trace):
        result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete and result.review_needed and len(reader.calls) == 1
    assert len(result.candidate_scenes) == 3
    assert result.candidate_scenes[-1].location == "楼上房间"
    assert result.candidate_scenes[-1].environment == "把台灯拉亮"
    assert result.range_conflicts[0]["evidence_line"] == 2
    assert result.range_conflicts[0]["evidence"] == "雾在路灯之间游动。"
    assert next(stage["data"] for stage in trace["stages"] if stage["stage"] == "scene_coverage.range_conflicts") == result.range_conflicts


@pytest.mark.asyncio
async def test_actual_room_change_cannot_consume_old_lamp_through_range_conflict():
    from src.extraction.semantic_review import collect_claims, project_semantic_fact, MEMORY_CONTRACT_VERSION
    from src.models.chapter_fact import FactSemanticReview

    body = "旧房间的白灯亮着。她走进另一间没有灯的房间。"
    response = {"scene_contexts": [
        snapshot(1, location="旧房间", location_line=1, environment="白灯亮着", environment_line=1),
        snapshot(2, scene_id=1, location="另一间房间", location_line=2, environment="白灯亮着", environment_line=1),
    ], "source_ranges": [source_range(1, 1), source_range(2, 2, scene_id=1)]}
    result = await review_scene_contexts(initial(body), body, SceneReader(response))
    assert result.complete and result.review_needed
    fact = ChapterFact(novel_id="qa", chapter_id=1, scene_contexts=result.candidate_scenes,
                       memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True)
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"],
        **{key: value for key, value in claim.items() if key != "id"},
        verdict="rejected" if claim["kind"] == "scene" and "另一间房间" in claim["claim"] else "supported",
        reason="Old room lamp does not establish lighting in the room explicitly without lamps")
        for claim in collect_claims(fact)]
    projected = project_semantic_fact(fact)
    assert len(projected.scene_contexts) == 1
    assert projected.scene_contexts[0].location == "旧房间"


@pytest.mark.asyncio
async def test_current_environment_never_borrows_a_flashback_range():
    body = "她想起旧屋里灯火明亮。现在她在院子里。"
    reader = SceneReader({"scene_contexts": [snapshot(2, scene_id=1, location="院子", location_line=2,
                    environment="灯火明亮", environment_line=1)],
        "source_ranges": [source_range(1, 1, frame="flashback"), source_range(2, 2, scene_id=1)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert not result.complete and result.candidate_scenes is None


@pytest.mark.asyncio
@pytest.mark.parametrize("same_source", [False, True])
async def test_identical_snapshot_repeated_same_source_is_idempotent_without_losing_new_observation(same_source):
    body = "屋里灯亮着。\n过了一会儿，屋里灯又亮起来了。"
    first = snapshot(1, location="屋里", location_line=1, environment="灯亮着", environment_line=1)
    second = dict(first) if same_source else snapshot(2, location="屋里", location_line=2,
        environment="灯又亮起来了", environment_line=2)
    reader = SceneReader({"scene_contexts": [first, second], "source_ranges": [source_range(1, 2)]})
    result = await review_scene_contexts(initial(body), body, reader)
    assert result.complete
    assert len(result.candidate_scenes) == (1 if same_source else 2)
    assert len(reader.calls) == 1
