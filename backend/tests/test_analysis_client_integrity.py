"""Provider success is distinct from a complete, valid extraction result."""
import httpx
import pytest

from src.infra.llm_client import LLMError, LLMOutputTruncatedError
from src.infra.openai_client import OpenAICompatibleClient


@pytest.mark.asyncio
async def test_length_limited_json_is_rejected_and_charged_as_failed(monkeypatch):
    records = []
    from src.infra import openai_client
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *args, **kwargs: records.append((args, kwargs)))
    response = {"choices": [{"finish_reason": "length", "message": {"content": '{"characters":[]}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20}}
    client = OpenAICompatibleClient("https://provider.test/v1", "test", "model")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=response))
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=transport))
    with pytest.raises(LLMOutputTruncatedError):
        await client.generate("system", "source", format={"type": "object"})
    assert len(records) == 1 and records[0][1]["success"] is False
    assert records[0][0][2].completion_tokens == 20


@pytest.mark.asyncio
async def test_optional_thinking_rejection_does_not_disable_supported_models(monkeypatch):
    import json
    payloads = []
    from src.infra import openai_client
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *args, **kwargs: None)
    def handle(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        if "thinking" in payload:
            return httpx.Response(400, text="thinking.type disabled is not supported by this model")
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]})
    client = OpenAICompatibleClient("https://provider.test/v1", "test", "model", capabilities={"disable_thinking": True})
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert (await client.generate("system", "source"))[0] == "OK"
    assert (await client.generate("system", "source"))[0] == "OK"
    assert ["thinking" in payload for payload in payloads] == [True, False, False]


def test_provider_request_ids_do_not_make_invalid_parameters_retryable():
    from src.extraction.chapter_fact_extractor import ChapterFactExtractor
    request = httpx.Request("POST", "https://provider.test/v1/chat/completions")
    cause = httpx.HTTPStatusError("bad request", request=request, response=httpx.Response(400, request=request))
    error = LLMError("Request id 021790500502503 invalid parameter")
    error.__cause__ = cause
    assert not ChapterFactExtractor._is_transient_error(error)


@pytest.mark.asyncio
async def test_reasoning_only_failure_is_accounted_and_next_retry_reserves_visible_room(monkeypatch):
    import json
    from src.infra import openai_client
    payloads, records = [], []
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *a, **kw: records.append((a, kw)))
    def handle(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        if len(payloads) == 1:
            return httpx.Response(200, json={
                "choices": [{"finish_reason": "length", "message": {"content": "", "reasoning_content": "reasoning"}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 1000, "total_tokens": 1020,
                          "completion_tokens_details": {"reasoning_tokens": 1000}},
            })
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}]})
    client = OpenAICompatibleClient("https://provider.test/v1", "test", "model", max_output_tokens=1800)
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert (await client.generate("system", "source", format={"type": "object"}, max_tokens=1000))[0] == {"ok": True}
    assert records[0][0][2].completion_tokens == 1000
    assert records[0][1]["success"] is False
    assert [p["max_tokens"] for p in payloads] == [1000, 1800]


@pytest.mark.asyncio
async def test_empty_choices_still_preserve_reported_usage(monkeypatch):
    from src.infra import openai_client
    records = []
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *a, **kw: records.append((a, kw)))
    client = OpenAICompatibleClient("https://provider.test/v1", "test", "model")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 3, "total_tokens": 23}}))
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=transport))
    with pytest.raises(LLMError, match="Empty choices"):
        await client.generate("system", "source")
    assert len(records) == 1 and records[0][0][2].total_tokens == 23
    assert records[0][1]["success"] is False


def test_construct_preserves_the_user_thinking_budget():
    from src.infra.llm_client import _construct
    cfg = dict(base_url="https://provider.test/v1", api_key="test", model="model",
        protocol="openai", capabilities={"disable_thinking": True})
    assert _construct(cfg, 2048).thinking_budget == 2048
    assert _construct(cfg, 0).thinking_budget == 0


@pytest.mark.asyncio
async def test_observed_reasoning_starvation_can_retry_once_without_changing_model_or_input(monkeypatch):
    import json
    from src.infra import openai_client
    payloads, records = [], []
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *a, **kw: records.append((a, kw)))
    def handle(request):
        payloads.append(json.loads(request.content))
        first = len(payloads) == 1
        return httpx.Response(200, json={"choices":[{"finish_reason":"length" if first else "stop",
            "message":{"content":"" if first else '{"ok":true}', "reasoning_content":"reasoning" if first else ""}}],
            "usage":{"prompt_tokens":10,"completion_tokens":1000 if first else 20,
                "total_tokens":1010 if first else 30,
                "completion_tokens_details":{"reasoning_tokens":1000 if first else 0}}})
    client = OpenAICompatibleClient("https://provider.test/v1", "test", "model", max_output_tokens=4000)
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    result, usage = await client.generate("system", "source", format={"type":"object"}, max_tokens=1000)
    assert result == {"ok":True}
    assert [p['max_tokens']for p in payloads] == [1000,2000]
    assert payloads[0]['model']==payloads[1]['model'] and payloads[0]['messages']==payloads[1]['messages']
    assert usage.total_tokens == 1040
    assert [kw.get('success',True)for _,kw in records] == [False,True]


@pytest.mark.asyncio
@pytest.mark.parametrize("cap,calls", [(1000, 1), (4000, 2)])
async def test_reasoning_retry_remains_bounded_and_accumulates_failed_usage(monkeypatch, cap, calls):
    from src.infra import openai_client
    requests = []
    monkeypatch.setattr(openai_client, "_record_analysis_usage", lambda *a, **kw: None)
    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"choices":[{"finish_reason":"length",
            "message":{"content":"", "reasoning_content":"reasoning"}}],
            "usage":{"prompt_tokens":10,"completion_tokens":1000,"total_tokens":1010,
                "completion_tokens_details":{"reasoning_tokens":1000}}})
    client = OpenAICompatibleClient("https://provider.test/v1", "test", "model", max_output_tokens=cap)
    monkeypatch.setattr(client, "_make_client", lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    with pytest.raises(LLMOutputTruncatedError) as caught:
        await client.generate("system", "source", format={"type":"object"}, max_tokens=1000)
    assert len(requests) == calls
    assert caught.value.usage.total_tokens == 1010 * calls
