"""Coverage, provenance and chronology must survive the real extraction path."""
from types import SimpleNamespace

import httpx
import pytest

from src.extraction.chapter_fact_extractor import ChapterFactExtractor, ExtractionError
from src.extraction.chapter_fact_extractor.chunking import _merge_chapter_facts, _split_chapter_text
from src.extraction.fact_validator import FactValidator
from src.infra.context_budget import compute_budget
from src.infra.llm_client import LlmUsage, LLMParseError, _extract_json
from src.models.chapter_fact import ChapterFact


@pytest.mark.parametrize("body", ["前" * 80000, "前" * 8000 + "\n" + "后" * 72000,
                                  "\n段落内容" * 18000])
def test_long_or_sparse_paragraphs_keep_the_entire_source(body):
    segments = _split_chapter_text(body, max_segment_len=6000)
    assert "".join(segments) == body
    assert all(0 < len(segment) <= 6000 for segment in segments)


def test_later_segment_state_wins_and_unknown_attendance_stays_unknown():
    first = ChapterFact(chapter_id=1, novel_id="qa", present_characters=["许宁"],
                        characters=[{"name": "许宁", "appearance": "被困在室内"}])
    last = ChapterFact(chapter_id=1, novel_id="qa", present_characters=None,
                       characters=[{"name": "许宁", "appearance": "已离开建筑"}])
    merged = _merge_chapter_facts([first, last], "qa", 1)
    assert merged.characters[0].appearance == "已离开建筑"
    assert merged.present_characters is None


def test_same_name_different_foreshadowing_targets_are_not_merged():
    first = ChapterFact(chapter_id=3, novel_id="qa", foreshadowing=[
        {"name": "旧信", "status": "pending", "canonical_id": "qa:1:旧信", "content": "第一封信是谁写的"}])
    last = ChapterFact(chapter_id=3, novel_id="qa", foreshadowing=[
        {"name": "旧信", "status": "paid_off", "payoff_of": "qa:2:旧信", "content": "另一封信的来历"}])
    assert len(_merge_chapter_facts([first, last], "qa", 3).foreshadowing) == 2


@pytest.mark.asyncio
async def test_json_retry_still_reads_the_end_of_the_chapter(monkeypatch):
    extractor = ChapterFactExtractor(SimpleNamespace())
    calls = []

    async def parse(_system, _prompt, novel, chapter, **kwargs):
        calls.append(kwargs["source_text"])
        if len(calls) == 1:
            raise ExtractionError("bad JSON")
        return ChapterFact(novel_id=novel, chapter_id=chapter), LlmUsage()

    monkeypatch.setattr(extractor, "_call_and_parse", parse)
    body = "开头。" * 3000 + "本章末他获救。"
    await extractor._extract_single("system", "qa", 1, body)
    assert calls == [body, body]


@pytest.mark.asyncio
async def test_failed_segment_cannot_be_reported_as_complete(monkeypatch):
    extractor = ChapterFactExtractor(SimpleNamespace())

    async def parse(_system, _prompt, novel, chapter, **kwargs):
        if kwargs["source_text"] == "结局":
            raise ExtractionError("bad JSON")
        return ChapterFact(novel_id=novel, chapter_id=chapter), LlmUsage()

    monkeypatch.setattr(extractor, "_call_and_parse", parse)
    with pytest.raises(ExtractionError, match="incomplete"):
        await extractor._extract_segmented("system", "qa", 1, ["开头", "结局"])


@pytest.mark.asyncio
async def test_small_context_model_segments_instead_of_discarding_tail(monkeypatch):
    from src.extraction.chapter_fact_extractor import extractor as module
    extractor = ChapterFactExtractor(SimpleNamespace())
    captured = []

    async def segmented(_system, novel, chapter, segments):
        captured.extend(segments)
        return ChapterFact(novel_id=novel, chapter_id=chapter), LlmUsage()

    monkeypatch.setattr(module, "get_budget", lambda: compute_budget(8192))
    monkeypatch.setattr(extractor, "_extract_segmented", segmented)
    body = "原文" * 10000 + "最后一行"
    _, _, meta = await extractor.extract("qa", 1, body)
    assert "".join(captured) == body
    assert meta.is_truncated is False
    assert meta.segment_count > 1


def test_empty_message_transport_errors_are_retryable():
    assert ChapterFactExtractor._is_transient_error(httpx.ConnectError(""))
    assert ChapterFactExtractor._is_transient_error(httpx.RemoteProtocolError(""))
    assert not ChapterFactExtractor._is_transient_error(ExtractionError("invalid JSON"))


def test_incomplete_structured_json_is_not_repaired_into_success():
    with pytest.raises(LLMParseError):
        _extract_json('{"characters":[{"name":"许宁"}],"events":[', allow_repair=False)


def test_validator_preserves_source_version_and_scene_context():
    fact = ChapterFact(chapter_id=1, novel_id="qa", source_digest="verified-source",
                       scene_contexts=[{"narrative_frame": "current", "time": "傍晚",
                                        "time_evidence": "到了傍晚"}])
    cleaned = FactValidator().validate(fact)
    assert cleaned.source_digest == "verified-source"
    assert cleaned.scene_contexts == fact.scene_contexts


def test_paraphrased_quotes_and_unsupported_setting_do_not_become_facts():
    from src.extraction.post_validate import apply_deterministic_fixes
    body = "傍晚，许宁回到了屋里。窗外下着大雨。"
    fact = ChapterFact(chapter_id=1, novel_id="qa", relationships=[
        {"person_a": "许宁", "person_b": "老陈", "relation_type": "朋友", "evidence": "两人相谈甚欢"}],
        scene_contexts=[{"narrative_frame": "current", "time": "傍晚", "time_evidence": "傍晚",
                         "environment": "暴风雪", "environment_evidence": "窗外飘着雪"}])
    cleaned = apply_deterministic_fixes(fact, body)
    assert cleaned.relationships == []
    assert cleaned.scene_contexts[0].time == "傍晚"
    assert cleaned.scene_contexts[0].environment == ""


def test_later_flashback_cannot_overwrite_current_segment_state():
    current = ChapterFact(novel_id="qa", chapter_id=1, characters=[{
        "name": "许宁", "appearance": "已获救", "appearance_frame": "current", "appearance_evidence": "他终于获救。"}])
    flashback = ChapterFact(novel_id="qa", chapter_id=1, characters=[{
        "name": "许宁", "appearance": "被困三日", "appearance_frame": "flashback", "appearance_evidence": "他想起曾被困了三日。"}])
    merged = _merge_chapter_facts([current, flashback], "qa", 1)
    assert merged.characters[0].appearance == "已获救"
    assert merged.characters[0].appearance_frame == "current"
    assert merged.characters[0].appearance_evidence == "他终于获救。"


def test_new_pending_questions_require_current_chapter_source_evidence():
    from src.extraction.post_validate import apply_deterministic_fixes
    body = "许宁从门缝下捡起一封没有署名的信。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, foreshadowing=[
        {"name": "信的作者", "content": "没有署名的信是谁写的", "seed_evidence": body},
        {"name": "旧问题", "content": "只在前章候选里出现", "seed_evidence": ""},
        {"name": "伪造引句", "content": "未知的人", "seed_evidence": "有人在窗外偷看"},
    ])
    assert [f.name for f in apply_deterministic_fixes(fact, body).foreshadowing] == ["信的作者"]


def test_unknown_or_paraphrased_character_states_are_not_current_facts():
    from src.extraction.post_validate import apply_deterministic_fixes
    body = "许宁坐在门口。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[{
        "name": "许宁", "appearance": "重伤未愈", "appearance_frame": "current", "appearance_evidence": "他身负重伤"}])
    cleaned = apply_deterministic_fixes(fact, body)
    assert cleaned.characters[0].appearance is None
    assert cleaned.characters[0].appearance_frame == "unknown"


def test_unknown_event_details_are_not_guessed_from_mentioned_names():
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[{"name": "老陈"}],
                       locations=[{"name": "山庄", "type": "建筑"}], events=[{
                           "summary": "有人讨论老陈的死因，计划明天去山庄", "type": "社交",
                           "participants": [], "location": None,
                       }])
    cleaned = FactValidator().validate(fact)
    assert cleaned.events[0].participants == []
    assert cleaned.events[0].location is None


def test_duplicate_character_validation_preserves_current_state_provenance():
    fact = ChapterFact(novel_id="qa", chapter_id=1, characters=[
        {"name": "许宁", "appearance": "已获救", "appearance_frame": "current", "appearance_evidence": "他终于获救。"},
        {"name": "许宁", "appearance": "被困三日", "appearance_frame": "flashback", "appearance_evidence": "他想起曾被困了三日。"},
    ])
    state = FactValidator().validate(fact).characters[0]
    assert state.appearance == "已获救"
    assert state.appearance_frame == "current"
    assert state.appearance_evidence == "他终于获救。"


def test_source_line_selection_restores_source_instead_of_repairing_quote():
    from src.extraction.chapter_fact_extractor.source_evidence import restore_source_quotes, quote_from_line
    body = "  许宁还被绑着。\n\n他说：‘绳子终于解开了。’\n门外下着雨。"
    data = {"characters": [{"appearance_evidence": '他说："绳子终于解开了"', "appearance_evidence_line": 2}],
            "scene_contexts": [{"environment_evidence": "门外……下着雨", "environment_evidence_line": 3}]}
    restore_source_quotes(data, body)
    assert data["characters"][0]["appearance_evidence"] == "他说：‘绳子终于解开了。’"
    assert data["scene_contexts"][0]["environment_evidence"] == "门外下着雨。"
    assert quote_from_line(body, True) == ""
    assert quote_from_line(body, 4) == ""


@pytest.mark.asyncio
async def test_whole_source_review_closes_answered_question_and_updates_state():
    body = "许宁被绑在椅子上。\n随后绳子被解开，他已获救。\n那封信依然没有署名。"
    async def generate(**kwargs):
        assert "绳子被解开" in kwargs["prompt"]
        return {"closed": [{"index": 0, "evidence": "", "evidence_line": 2, "resolution": "已获救"}],
                "state_updates": [{"name": "许宁", "appearance": "已获救，绳子已解开", "evidence": "",
                                   "evidence_line": 2, "narrative_frame": "current"}]}, LlmUsage(10, 20, 30)
    fact = ChapterFact(novel_id="qa", chapter_id=1, present_characters=["许宁"],
                       characters=[{"name": "许宁", "appearance": "被绑", "appearance_frame": "current",
                                    "appearance_evidence": "许宁被绑在椅子上。"}],
                       foreshadowing=[{"name": "能否获救", "content": "是否能脱困"}, {"name": "信的作者"}])
    usage = LlmUsage()
    await ChapterFactExtractor(SimpleNamespace(generate=generate))._review_chapter_deltas(fact, body, "", usage)
    assert [f.name for f in fact.foreshadowing] == ["信的作者"]
    assert fact.characters[0].appearance == "已获救，绳子已解开"
    assert fact.characters[0].appearance_evidence == "随后绳子被解开，他已获救。"
    assert usage.total_tokens == 30


@pytest.mark.asyncio
async def test_unresolved_forecast_and_flashback_cannot_be_rewritten_by_review():
    async def generate(**kwargs):
        return {"closed": [], "unsupported": [{"index": 0, "reason": "尚未发生"}], "state_updates": [
            {"name": "许宁", "appearance": "穿旧军装", "evidence_line": 1, "narrative_frame": "current"}]}, LlmUsage()
    fact = ChapterFact(novel_id="qa", chapter_id=1, present_characters=["许宁"],
                       characters=[{"name": "许宁", "appearance": "穿旧军装", "appearance_frame": "flashback",
                                    "appearance_evidence": "那年他穿着旧军装。"}],
                       foreshadowing=[{"name": "未来相见", "content": "将在何处相见"}])
    await ChapterFactExtractor(SimpleNamespace(generate=generate))._review_chapter_deltas(
        fact, "那年他穿着旧军装。\n以后我们会相见。", "", LlmUsage())
    assert len(fact.foreshadowing) == 1
    assert fact.characters[0].appearance_frame == "flashback"


@pytest.mark.asyncio
async def test_question_identity_uses_prior_target_not_rewritten_description():
    import json
    async def generate(**kwargs):
        parsed = json.loads(kwargs["prompt"])
        assert parsed["pending"][0]["question"] == "钱要用来做什么"
        assert parsed["pending"][0]["candidate_description"] == "具体娶谁"
        return {"closed": [], "state_updates": []}, LlmUsage()
    target = {"id": "qa:1:钱的用途", "source_chapter": 1, "content": "钱要用来做什么"}
    fact = ChapterFact(novel_id="qa", chapter_id=2, foreshadowing=[{
        "name": "钱的用途", "canonical_id": target["id"], "content": "具体娶谁"}])
    await ChapterFactExtractor(SimpleNamespace(generate=generate))._review_chapter_deltas(
        fact, "钱用来娶亲。", "FS_CANDIDATE " + json.dumps(target), LlmUsage())


def test_daytime_cannot_be_inferred_from_habitual_frequency():
    from src.extraction.post_validate import apply_deterministic_fixes
    body = "他每天和姑娘们聊天。晨光落在窗上。"
    fact = ChapterFact(novel_id="qa", chapter_id=1, scene_contexts=[
        {"narrative_frame": "current", "time": "白天", "time_evidence": "他每天和姑娘们聊天。"},
        {"narrative_frame": "current", "time": "晨光", "time_evidence": "晨光落在窗上。"}])
    assert [s.time for s in apply_deterministic_fixes(fact, body).scene_contexts] == ["晨光"]


def test_schema_valid_accomplice_relation_keeps_its_meaning():
    from src.extraction.post_validate import apply_deterministic_fixes
    fact = ChapterFact(novel_id="qa", chapter_id=1, relationships=[
        {"person_a": "许宁", "person_b": "陈安", "relation_type": "同伙"}])
    assert apply_deterministic_fixes(fact).relationships[0].relation_type == "同伙"
