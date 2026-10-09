import json

import pytest

from src.extraction.review_reply_protocol import generate_review_reply
from src.infra.llm_client import LlmUsage


@pytest.mark.asyncio
async def test_shortened_id_retries_with_exact_enum_and_accounts_for_both_paid_calls():
    expected = "abcdef1234567890abcdef1234567890"
    schema = {"type": "object", "properties": {"items": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "supported": {"type": "boolean"}},
        "required": ["id", "supported"]}}}, "required": ["items"]}

    class Model:
        calls = 0

        async def generate(self, **request):
            self.calls += 1
            assert request["format"]["properties"]["items"]["items"]["properties"]["id"]["enum"] == [expected]
            payload = json.loads(request["prompt"])
            assert payload["claims"][0]["id"] == expected
            if self.calls == 2:
                assert payload["protocol_errors"]["expected_ids"] == [expected]
            return {"items": [{"id": expected[:-4] if self.calls == 1 else expected, "supported": False}]}, LlmUsage(1, 2, 3)

    model = Model()
    response, usage = await generate_review_reply(model, system="核源，不猜", prompt=json.dumps({"claims": [{"id": expected}]}), format=schema)
    assert response["items"][0] == {"id": expected, "supported": False}
    assert model.calls == 2 and usage.total_tokens == 6
    assert "enum" not in schema["properties"]["items"]["items"]["properties"]["id"]


@pytest.mark.asyncio
async def test_two_bad_responses_remain_bad_without_approximate_matching():
    schema = {"type": "object", "properties": {"decisions": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "verdict": {"type": "string"}},
        "required": ["id", "verdict"]}}}, "required": ["decisions"]}

    class Model:
        async def generate(self, **request):
            return {"decisions": [{"id": "almost", "verdict": "supported"}]}, LlmUsage()

    response, _ = await generate_review_reply(Model(), system="核源", prompt=json.dumps({"queries": [{"id": "exact"}]}), format=schema)
    assert response["decisions"][0]["id"] == "almost"


@pytest.mark.asyncio
async def test_correct_ids_with_missing_required_source_fields_get_bounded_retry():
    schema = {"type": "object", "properties": {"contexts": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "source_line": {"type": ["integer", "null"]}},
        "required": ["id", "source_line"]}}}, "required": ["contexts"]}

    class Model:
        calls = 0

        async def generate(self, **request):
            self.calls += 1
            return {"contexts": [{"id": "exact", **({"source_line": None} if self.calls == 2 else {})}]}, LlmUsage()

    model = Model()
    response, _ = await generate_review_reply(model, system="核源", prompt=json.dumps({"queries": [{"id": "exact"}]}), format=schema)
    assert response["contexts"][0]["source_line"] is None and model.calls == 2


@pytest.mark.asyncio
async def test_second_call_failure_preserves_usage_from_first_protocol_reply():
    schema = {"type": "object", "properties": {"contexts": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}}}}

    class Failure(RuntimeError):
        usage = LlmUsage(3, 4, 7)

    class Model:
        calls = 0

        async def generate(self, **request):
            self.calls += 1
            if self.calls == 2:
                raise Failure("provider stopped")
            return {"contexts": []}, LlmUsage(1, 2, 3)

    with pytest.raises(Failure) as raised:
        await generate_review_reply(Model(), system="核源", prompt=json.dumps({"queries": [{"id": "exact"}]}), format=schema)
    assert raised.value.usage.total_tokens == 10
