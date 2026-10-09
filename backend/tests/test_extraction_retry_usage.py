"""Failed paid attempts count once at each extraction aggregation boundary."""
from types import SimpleNamespace
import json

import httpx
import pytest

from src.extraction.chapter_fact_extractor import ChapterFactExtractor, ExtractionError
from src.extraction.chapter_fact_extractor import extractor as module
from src.infra.llm_client import LlmUsage, LLMOutputTruncatedError
from src.models.chapter_fact import ChapterFact


def charged_error(tokens, kind=ExtractionError, message="invalid structured output"):
    error = kind(message)
    error.usage = LlmUsage(prompt_tokens=tokens, completion_tokens=tokens * 2, total_tokens=tokens * 3)
    return error


def charged_usage(tokens):
    return LlmUsage(prompt_tokens=tokens, completion_tokens=tokens * 2, total_tokens=tokens * 3)


def assert_charge(usage, tokens):
    assert usage.prompt_tokens == tokens
    assert usage.completion_tokens == tokens * 2
    assert usage.total_tokens == tokens * 3


class PaidResponses:
    max_output_tokens = 16384

    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    async def generate(self, **request):
        self.calls.append(request)
        item = next(self.responses)
        if isinstance(item, Exception):
            raise item
        result, tokens = item
        return result, charged_usage(tokens)


@pytest.fixture
def no_backoff(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    return waits


@pytest.mark.asyncio
async def test_single_json_retry_includes_failed_usage_before_success(monkeypatch):
    extractor = ChapterFactExtractor(SimpleNamespace())
    outcomes = iter([charged_error(7), (ChapterFact(novel_id="qa", chapter_id=1), charged_usage(5))])

    async def call(*args, **kwargs):
        item = next(outcomes)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(extractor, "_call_and_parse", call)
    _, usage = await extractor._extract_single("s", "qa", 1, "原文。")
    assert_charge(usage, 12)


@pytest.mark.asyncio
async def test_single_both_failures_attach_complete_usage_to_terminal_error(monkeypatch):
    extractor = ChapterFactExtractor(SimpleNamespace())
    outcomes = iter([charged_error(7), charged_error(5)])

    async def call(*args, **kwargs):
        raise next(outcomes)

    monkeypatch.setattr(extractor, "_call_and_parse", call)
    with pytest.raises(ExtractionError, match="after 2 attempts") as failed:
        await extractor._extract_single("s", "qa", 1, "原文。")
    assert_charge(failed.value.usage, 12)
    assert_charge(failed.value.__cause__.usage, 5)


@pytest.mark.asyncio
async def test_nonretryable_provider_rejection_keeps_failed_usage(monkeypatch):
    extractor = ChapterFactExtractor(SimpleNamespace())
    error = charged_error(7)
    request = httpx.Request("POST", "https://example.invalid")
    error.__cause__ = httpx.HTTPStatusError("rejected", request=request, response=httpx.Response(422, request=request))
    calls = []

    async def call(*args, **kwargs):
        calls.append(1)
        raise error

    monkeypatch.setattr(extractor, "_call_and_parse", call)
    with pytest.raises(ExtractionError, match="unchanged request not retried") as failed:
        await extractor._extract_single("s", "qa", 1, "原文。")
    assert_charge(failed.value.usage, 7)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_transient_failure_then_success_counts_each_call_once(no_backoff):
    reader = PaidResponses([charged_error(7, httpx.ConnectError, "network"), ({}, 5)])
    extractor = ChapterFactExtractor(reader)
    _, usage = await extractor._call_and_parse("s", "p", "qa", 1, source_text="原文。")
    assert_charge(usage, 12)
    assert no_backoff == [30]


@pytest.mark.asyncio
async def test_exhausted_transient_calls_attach_the_complete_usage(no_backoff):
    reader = PaidResponses([charged_error(7, httpx.ConnectError, "network") for _ in range(6)])
    extractor = ChapterFactExtractor(reader)
    with pytest.raises(httpx.ConnectError) as failed:
        await extractor._call_and_parse("s", "p", "qa", 1, source_text="原文。")
    assert_charge(failed.value.usage, 42)
    assert len(reader.calls) == 6
    assert no_backoff == [30, 60, 120, 240, 480]


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["not an object", None, [{}, {}], {"characters": [{"name": None}]}])
async def test_paid_parse_failure_survives_real_json_retry_without_double_count(invalid):
    reader = PaidResponses([(invalid, 7), ({}, 5)])
    extractor = ChapterFactExtractor(reader)
    _, usage = await extractor._extract_single("s", "qa", 1, "原文。")
    assert_charge(usage, 12)
    assert len(reader.calls) == 2


@pytest.mark.asyncio
async def test_nested_transport_and_json_retries_keep_all_three_charges(no_backoff):
    reader = PaidResponses([charged_error(3, httpx.ConnectError, "network"), ("not an object", 7), ({}, 5)])
    extractor = ChapterFactExtractor(reader)
    _, usage = await extractor._extract_single("s", "qa", 1, "原文。")
    assert_charge(usage, 15)
    assert len(reader.calls) == 3


@pytest.mark.asyncio
async def test_both_real_parse_failures_propagate_aggregate_usage():
    reader = PaidResponses([("not an object", 7), ("still invalid", 5)])
    extractor = ChapterFactExtractor(reader)
    with pytest.raises(ExtractionError) as failed:
        await extractor._extract_single("s", "qa", 1, "原文。")
    assert_charge(failed.value.usage, 12)
    assert_charge(failed.value.__cause__.usage, 5)


@pytest.mark.asyncio
async def test_segment_retry_counts_earlier_and_later_successes(monkeypatch):
    extractor = ChapterFactExtractor(SimpleNamespace())
    outcomes = iter([4, charged_error(7), 5, 2])

    async def call(*args, **kwargs):
        item = next(outcomes)
        if isinstance(item, Exception):
            raise item
        return ChapterFact(novel_id="qa", chapter_id=1), charged_usage(item)

    monkeypatch.setattr(extractor, "_call_and_parse", call)
    _, usage = await extractor._extract_segmented("s", "qa", 1, ["前段", "中段", "末段"])
    assert_charge(usage, 18)


@pytest.mark.asyncio
async def test_failed_segment_attaches_prior_success_and_both_failed_calls(monkeypatch):
    extractor = ChapterFactExtractor(SimpleNamespace())
    outcomes = iter([4, charged_error(7), charged_error(5)])

    async def call(*args, **kwargs):
        item = next(outcomes)
        if isinstance(item, Exception):
            raise item
        return ChapterFact(novel_id="qa", chapter_id=1), charged_usage(item)

    monkeypatch.setattr(extractor, "_call_and_parse", call)
    with pytest.raises(ExtractionError, match="incomplete") as failed:
        await extractor._extract_segmented("s", "qa", 1, ["前段", "末段"])
    assert_charge(failed.value.usage, 16)


@pytest.mark.asyncio
async def test_real_segment_nested_retries_are_not_added_twice(no_backoff):
    reader = PaidResponses([({}, 4), charged_error(3, httpx.ConnectError, "network"),
                            ("not an object", 7), ({}, 5)])
    extractor = ChapterFactExtractor(reader)
    _, usage = await extractor._extract_segmented("s", "qa", 1, ["前段", "末段"])
    assert_charge(usage, 19)
    assert len(reader.calls) == 4


@pytest.mark.asyncio
async def test_merge_failure_after_paid_segments_retains_usage(monkeypatch):
    reader = PaidResponses([({}, 4), ({}, 6)])
    extractor = ChapterFactExtractor(reader)

    def merge(*args, **kwargs):
        raise ValueError("merge failed")

    monkeypatch.setattr(module, "_merge_chapter_facts", merge)
    with pytest.raises(ValueError, match="merge failed") as failed:
        await extractor._extract_segmented("s", "qa", 1, ["前段", "末段"])
    assert_charge(failed.value.usage, 10)


def state_fact():
    return ChapterFact(novel_id="qa", chapter_id=3, characters=[{"name": "她"}], present_characters=["她"])


@pytest.mark.asyncio
async def test_complete_chapter_retry_accounts_each_failed_response_once(no_backoff):
    reader = PaidResponses([charged_error(3, httpx.ConnectError, "network"), charged_error(5)])
    extractor = ChapterFactExtractor(reader)
    fact = state_fact()
    usage = charged_usage(7)
    await extractor._review_chapter_deltas(fact, "她坐下来。", "", usage)
    assert_charge(usage, 15)
    assert len(reader.calls) == 2
    assert fact.characters[0].affect_review_needed


@pytest.mark.asyncio
async def test_complete_chapter_truncation_with_no_room_to_retry_keeps_charge():
    reader = PaidResponses([charged_error(5, LLMOutputTruncatedError)])
    reader.max_output_tokens = 512
    extractor = ChapterFactExtractor(reader)
    usage = charged_usage(7)
    await extractor._review_chapter_deltas(state_fact(), "她坐下来。", "", usage)
    assert_charge(usage, 12)
    assert len(reader.calls) == 1


def payoff_case():
    body = "她确认旧信出自父亲。"
    fact = ChapterFact(novel_id="qa", chapter_id=3, foreshadowing=[{
        "name": "旧信", "status": "paid_off", "payoff_of": "qa:1:信", "resolution": "父亲写的",
        "payoff_evidence": body,
    }])
    context = "FS_CANDIDATE " + json.dumps({"id": "qa:1:信", "source_chapter": 1,
                                           "source_digest": "source", "name": "信的作者", "content": "谁写的信"})
    return fact, body, context


@pytest.mark.asyncio
async def test_failed_payoff_confirmation_keeps_charge_and_unverified_state():
    reader = PaidResponses([charged_error(7)])
    extractor = ChapterFactExtractor(reader)
    fact, body, context = payoff_case()
    usage = charged_usage(5)
    await extractor._review_payoffs(fact, body, context, usage)
    assert_charge(usage, 12)
    assert not fact.foreshadowing[0].payoff_reviewed


@pytest.mark.asyncio
async def test_successful_but_invalid_payoff_response_counts_once():
    reader = PaidResponses([({"confirmed": "invalid"}, 7)])
    extractor = ChapterFactExtractor(reader)
    fact, body, context = payoff_case()
    usage = charged_usage(5)
    await extractor._review_payoffs(fact, body, context, usage)
    assert_charge(usage, 12)
    assert not fact.foreshadowing[0].payoff_reviewed


@pytest.mark.asyncio
async def test_error_without_provider_usage_preserves_known_earlier_charge(no_backoff):
    reader = PaidResponses([charged_error(3, httpx.ConnectError, "network"), ExtractionError("bad JSON"), ({}, 5)])
    extractor = ChapterFactExtractor(reader)
    _, usage = await extractor._extract_single("s", "qa", 1, "原文。")
    assert_charge(usage, 8)
