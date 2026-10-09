"""一致性模型异常输出不能被当作「未检出矛盾」。"""

import pytest

from app.core.analysis_engine import ensure_analysis_engine_importable

ensure_analysis_engine_importable()
from src.services import consistency_service
from src.models.chapter_fact import ChapterFact, ItemEventFact


def test_parse_findings_accepts_complete_empty_array():
    assert consistency_service._parse_findings("[]", "足够长的章节正文") == []


def test_parse_findings_drops_model_explanations_that_explicitly_say_no_conflict():
    body = "挂钟一直停在三点十七分。"
    raw = (
        '[{"sentence":"挂钟一直停在三点十七分。",'
        '"issue":"正文与规则完全一致，因此不构成违反。",'
        '"severity":"high"},'
        '{"sentence":"挂钟一直停在三点十七分。",'
        '"issue":"正文符合规则，未违反。",'
        '"severity":"无冲突"}]'
    )
    assert consistency_service._parse_findings(raw, body) == []


def test_parse_findings_keeps_real_conflict_even_with_word_inconsistent():
    body = "挂钟走到三点十八分。"
    raw = (
        '[{"sentence":"挂钟走到三点十八分。",'
        '"issue":"与永远停在三点十七分的规则不一致，构成冲突。",'
        '"severity":"high"}]'
    )
    assert len(consistency_service._parse_findings(raw, body)) == 1


def test_clock_geometry_detects_mismatched_minute_hand_without_qa_specific_phrase():
    body = "废站墙上的挂钟，分针指到12，时针过3一点——三点十七分，停了一动不动。"
    findings = consistency_service._clock_geometry_findings(body)
    assert len(findings) == 1
    assert findings[0]["status"] == "confirmed"
    assert findings[0]["source"] == "clock_geometry"
    assert "分针指到12" in findings[0]["sentence"]
    assert len(consistency_service._clock_geometry_findings(
        "塔楼的时钟分针指到9——四点二十分，秒针也停了。"
    )) == 1


@pytest.mark.asyncio
async def test_clock_geometry_scans_beyond_model_text_limit(monkeypatch):
    class EmptyModel:
        async def generate(self, **kwargs):
            assert len(kwargs["prompt"]) < 10_000
            return "[]", None

    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: EmptyModel())
    body = "普通叙述。" * 1700 + "墙上的挂钟分针指到12——三点十七分。"
    findings = await consistency_service.check_chapter_consistency(body, "")
    assert len(findings) == 1
    assert findings[0]["source"] == "clock_geometry"


@pytest.mark.parametrize("body", [
    "墙上的挂钟分针指到3——三点十五分，纹丝不动。",
    "她回忆起挂钟分针指到12——三点十七分的幻觉。",
    "“挂钟分针指到12——三点十七分。”他开玩笑说。",
    "两只挂钟并排挂着，左边分针指到12，右边显示三点十七分。",
])
def test_clock_geometry_avoids_consistent_or_nonfactual_claims(body):
    assert consistency_service._clock_geometry_findings(body) == []


@pytest.mark.asyncio
async def test_semantic_verifier_drops_compatible_coin_and_nested_location(monkeypatch):
    import json

    body = "硬币另一面磨得几乎看不出纹路。旧票B在家中床头柜抽屉里。" * 3
    world = "第2章：硬币边缘磨得发亮。第1章：床头柜抽屉里叠着旧T恤，底下压着旧票B。"
    candidates = [
        {"sentence": "硬币另一面磨得几乎看不出纹路。", "issue": "与边缘磨亮冲突", "evidence": "硬币边缘磨得发亮。", "severity": "medium"},
        {"sentence": "旧票B在家中床头柜抽屉里。", "issue": "与T恤底下冲突", "evidence": "床头柜抽屉里叠着旧T恤，底下压着旧票B。", "severity": "medium"},
    ]

    class FakeModel:
        calls = 0

        async def generate(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return json.dumps(candidates, ensure_ascii=False), None
            return json.dumps([
                {"index": 0, "verdict": "compatible", "reason": "边缘与另一面不是同一表面"},
                {"index": 1, "verdict": "compatible", "reason": "T恤在抽屉中，票可同时在两者之下"},
            ], ensure_ascii=False), None

    model = FakeModel()
    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: model)
    assert await consistency_service.check_chapter_consistency(body, world) == []
    assert model.calls == 2


@pytest.mark.asyncio
async def test_missing_exact_evidence_is_uncertain_not_confirmed(monkeypatch):
    body = "旧票B出现在废站月台。" * 4

    class FakeModel:
        async def generate(self, **_kwargs):
            return ('[{"sentence":"旧票B出现在废站月台。",'
                    '"issue":"据说与前文冲突","evidence":"前文说它在厨房",'
                    '"severity":"high"}]', None)

    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: FakeModel())
    result = await consistency_service.check_chapter_consistency(body, "旧票B一直在家中床头柜抽屉。")
    assert len(result) == 1
    assert result[0]["status"] == "uncertain"
    assert "未找到" in result[0]["verification_note"]


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", ["confirmed", "compatible", "uncertain"])
async def test_invalid_evidence_gets_one_literal_repair_then_independent_verdict(monkeypatch, verdict):
    import json
    body = "沈宁记得亲眼看到来客进了仓库。" * 4
    world = "她当晚只在值班室看了仓库录像，并未到仓库现场。"

    class Model:
        calls = []

        async def generate(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return json.dumps([{"sentence": "沈宁记得亲眼看到来客进了仓库。", "issue": "录像观察被改为亲眼现场", "evidence": "第二章说她只是看录像（不是现场）"}], ensure_ascii=False), None
            if len(self.calls) == 2:
                return json.dumps([{"index": 0, "evidence": world}], ensure_ascii=False), None
            return json.dumps([{"index": 0, "verdict": verdict, "reason": "核对观察来源"}], ensure_ascii=False), None

    model = Model()
    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: model)
    findings = await consistency_service.check_chapter_consistency(body, world)
    assert len(model.calls) == 3
    assert "原句" in model.calls[1]["prompt"]
    if verdict == "compatible":
        assert findings == []
    else:
        assert len(findings) == 1 and findings[0]["status"] == verdict
        assert findings[0]["evidence"] == world


@pytest.mark.asyncio
@pytest.mark.parametrize("repair", [
    [{"index": True, "evidence": "她在家。"}],
    [{"index": 9, "evidence": "她在家。"}],
    [{"index": 0, "evidence": "她在家。", "confirmed": True}],
    [{"index": 0, "evidence": "凭空编造的句子。"}],
])
async def test_literal_repair_cannot_confirm_or_retarget_a_finding(monkeypatch, repair):
    import json
    body = "她声称在仓库看到了来客。" * 5

    class Model:
        calls = 0

        async def generate(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return json.dumps([{"sentence": "她声称在仓库看到了来客。", "issue": "来源冲突", "evidence": "前文明确写在家"}], ensure_ascii=False), None
            return json.dumps(repair, ensure_ascii=False), None

    model = Model()
    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: model)
    result = await consistency_service.check_chapter_consistency(body, "她在家。")
    assert model.calls == 2 and result[0]["status"] == "uncertain"
    assert "未找到" in result[0]["verification_note"]


@pytest.mark.asyncio
async def test_exact_evidence_still_needs_explicit_entailment_verdict(monkeypatch):
    import json

    body = "旧票B出现在废站月台，却没有任何人从家中取出它。" * 3
    world = "旧票B一直放在家中床头柜抽屉。"

    class FakeModel:
        calls = 0

        async def generate(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return json.dumps([{
                    "sentence": "旧票B出现在废站月台，却没有任何人从家中取出它。",
                    "issue": "位置与取得过程冲突", "evidence": world,
                    "severity": "high",
                }], ensure_ascii=False), None
            return '[{"index":0,"verdict":"confirmed","reason":"同一旧票没有取出却同时在家和车站"}]', None

    model = FakeModel()
    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: model)
    findings = await consistency_service.check_chapter_consistency(body, world)
    assert model.calls == 2
    assert len(findings) == 1
    assert findings[0]["status"] == "confirmed"
    assert findings[0]["evidence"] == world


@pytest.mark.asyncio
@pytest.mark.parametrize("prior,new_sentence,verdict", [
    ("宁岚昨夜穿着睡袍。", "次日下午，宁岚穿好外套走向校门。", "compatible"),
    ("宁岚刚才紧张地拽着衣角。", "得知孩子已平安脱险，宁岚松开衣角，舒了口气。", "compatible"),
    ("薛安骨折，不能下地。", "治疗三个月后医生拆掉石膏，薛安慢慢走到院里。", "compatible"),
    ("薛安被羁押在看守所。", "判决撤销后，薛安办完释放手续走出看守所。", "compatible"),
    ("薛安重伤卧床，不能下地。", "当天，薛安独自搬起石磨，跑上山坡。", "confirmed"),
    ("薛安仍被羁押在看守所。", "天刚亮，薛安独自驾车离开城门。", "confirmed"),
    ("薛安昨夜已经死亡。", "第二天，薛安照常来到食堂吃饭。", "confirmed"),
])
async def test_state_transition_policy_reaches_detector_and_verifier_with_source_context(monkeypatch, prior, new_sentence, verdict):
    import json

    body = new_sentence + "街上开始有人走动，门边的木椅还是原来的位置。" * 4
    prompts = []

    class SourceFixtureModel:
        async def generate(self, **kwargs):
            prompts.append(kwargs["prompt"])
            if len(prompts) == 1:
                return json.dumps([{
                    "sentence": new_sentence, "evidence": prior,
                    "issue": "人物状态改变，需要核对时间与转变依据", "severity": "high",
                }], ensure_ascii=False), None
            return json.dumps([{
                "index": 0, "verdict": verdict,
                "reason": "原文中的过渡成立" if verdict == "compatible" else "原文未提供改变持续处境的依据",
            }], ensure_ascii=False), None

    monkeypatch.setattr(consistency_service, "get_llm_client", SourceFixtureModel)
    findings = await consistency_service.check_chapter_consistency(body, prior)

    assert len(prompts) == 2
    for prompt in prompts:
        assert new_sentence in prompt
        assert prior in prompt
        assert "衣着、动作和临时情绪" in prompt
        assert "死亡、羁押、重伤" in prompt
        assert "作者明确的永久规则仍优先" in prompt
    if verdict == "compatible":
        assert findings == []
    else:
        assert len(findings) == 1
        assert findings[0]["status"] == "confirmed"
        assert findings[0]["sentence"] == new_sentence


@pytest.mark.asyncio
async def test_verifier_failure_leaves_candidate_uncertain(monkeypatch):
    body = "旧票B出现在废站月台。" * 4
    world = "旧票B一直放在家中床头柜抽屉。"

    class FakeModel:
        calls = 0

        async def generate(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return ('[{"sentence":"旧票B出现在废站月台。",'
                        '"issue":"位置可能冲突","evidence":"旧票B一直放在家中床头柜抽屉。"}]', None)
            return "not JSON", None

    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: FakeModel())
    findings = await consistency_service.check_chapter_consistency(body, world)
    assert findings[0]["status"] == "uncertain"
    assert "未能确认" in findings[0]["verification_note"]


def test_world_state_keeps_recent_events_and_relationships():
    state = consistency_service._format_world_state(
        [], [],
        [{"summary": f"事件{i}"} for i in range(21)],
        [{"person_a": "甲", "person_b": "乙", "relation_type": f"关系{i}"} for i in range(21)],
    )
    assert "事件0" not in state
    assert "事件20" in state
    assert "关系0" not in state
    assert "关系20" in state


def test_world_state_keeps_event_source_chapter_and_literal_evidence():
    evidence = "她请值班员回放，屏幕上那个人走进了仓库。"
    state = consistency_service._format_world_state([], [], [
        {"chapter": 2, "summary": "她通过录像看到有人进仓库", "actor": "沈宁", "evidence": evidence},
    ], [])
    assert "第2章" in state
    assert evidence in state
    assert "原句" in state


@pytest.mark.parametrize("raw", ["", "[{\"sentence\": \"原句\"", "not JSON"])
def test_parse_findings_rejects_incomplete_response(raw):
    with pytest.raises(ValueError):
        consistency_service._parse_findings(raw, "足够长的章节正文")


@pytest.mark.asyncio
async def test_check_chapter_reports_truncated_model_response(monkeypatch):
    class TruncatedModel:
        async def generate(self, **kwargs):
            assert kwargs["max_tokens"] == 4096
            assert "最多报告 3 处" in kwargs["prompt"]
            return '[{"sentence": "章节正文", "issue": "矛盾"}', None

    monkeypatch.setattr(consistency_service, "get_llm_client", lambda: TruncatedModel())
    with pytest.raises(RuntimeError, match="回复不完整"):
        await consistency_service.check_chapter_consistency(
            "章节正文" * 20, "已有设定"
        )


@pytest.mark.asyncio
async def test_world_state_uses_only_prior_written_facts(monkeypatch):
    facts = [
        ChapterFact(
            novel_id="130", chapter_id=0,
            events=[{"summary": "计划中的结局", "type": "其他"}],
            item_events=[ItemEventFact(item_name="车票", item_type="车票", action="丢失", description="计划中才丢失")],
        ),
        ChapterFact(
            novel_id="130", chapter_id=1,
            events=[{"summary": "第一章已发生事件", "type": "其他"}],
            item_events=[
                ItemEventFact(item_name="车票", item_type="车票", action="发现", description="今晚从排水沟捡到的干爽新票"),
                ItemEventFact(item_name="旧车票", item_type="车票", action="保存", description="三年前找到的湿旧票，放在抽屉"),
            ],
        ),
    ]

    async def entities(_novel_id, *, chapter_end, verified_only):
        assert chapter_end == 3
        assert verified_only is True
        return []

    async def foreshadowing(_novel_id, *, include_planned, chapter_end, verified_only):
        assert include_planned is False
        assert chapter_end == 3
        assert verified_only is True
        return []

    async def load_facts(_novel_id, *, chapter_end, verified_only):
        assert chapter_end == 3
        assert verified_only is True
        return facts

    monkeypatch.setattr(consistency_service, "get_all_entities", entities)
    monkeypatch.setattr(consistency_service, "get_foreshadowing_list", foreshadowing)
    monkeypatch.setattr(consistency_service, "_load_chapter_facts", load_facts)

    state = await consistency_service.load_world_state("130", chapter_end=3, focus_text="他拿着车票想起往事。")
    assert "第一章已发生事件" in state
    assert "计划中的结局" not in state
    assert "计划中才丢失" not in state
    assert "排水沟捡到的干爽新票" in state
    assert "湿旧票，放在抽屉" in state
