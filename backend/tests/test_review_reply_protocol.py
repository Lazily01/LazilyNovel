import json

import pytest

from src.extraction.review_reply_protocol import generate_review_reply, generate_split_on_truncation
from src.infra.llm_client import LLMOutputTruncatedError, LlmUsage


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


def charged(tokens):
    return LlmUsage(prompt_tokens=tokens, completion_tokens=tokens * 2, total_tokens=tokens * 3)


def cut_off(tokens):
    error = LLMOutputTruncatedError("structured output reached the provider limit")
    error.usage = charged(tokens)
    return error


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_id,expected_tokens", [("a", 15), ("b", 21)])
async def test_split_failure_carries_parent_and_completed_sibling_usage(failed_id, expected_tokens):
    def build(items, *, split=False):
        return {"prompt": json.dumps(items)}

    class Model:
        async def generate(self, **request):
            items = json.loads(request["prompt"])
            if len(items) > 1:
                raise cut_off(1)
            if items[0] == failed_id:
                raise cut_off(4)
            return {"items": [{"id": items[0]}]}, charged(2)

    with pytest.raises(LLMOutputTruncatedError) as raised:
        await generate_split_on_truncation(Model(), build, ["a", "b"], response_key="items")
    assert raised.value.usage.total_tokens == expected_tokens


@pytest.mark.asyncio
async def test_cut_off_reply_is_reasked_in_halves_that_only_see_their_own_items():
    seen = []

    def build(subset, *, split=False):
        seen.append((list(subset), split))
        return {"prompt": json.dumps({"ids": list(subset)}), "format": {}}

    class Model:
        async def generate(self, **request):
            ids = json.loads(request["prompt"])["ids"]
            if len(ids) > 1:
                raise cut_off(1)
            return {"items": [{"id": ids[0]}]}, charged(2)

    response, usage = await generate_split_on_truncation(Model(), build, ["a", "b"], response_key="items")
    assert seen == [(["a", "b"], False), (["a"], True), (["b"], True)]
    assert response["items"] == [{"id": "a"}, {"id": "b"}]
    # The refused attempt was paid for too; losing its charge would undercount.
    assert usage.total_tokens == 3 + 6 + 6


@pytest.mark.asyncio
async def test_one_item_that_still_reaches_the_cap_is_raised_not_answered_empty():
    calls = []

    def build(subset, *, split=False):
        return {"prompt": json.dumps({"ids": list(subset)}), "format": {}}

    class Model:
        async def generate(self, **request):
            calls.append(request)
            raise cut_off(4)

    with pytest.raises(LLMOutputTruncatedError) as raised:
        await generate_split_on_truncation(Model(), build, ["only"], response_key="items")
    assert len(calls) == 1
    assert raised.value.usage.total_tokens == 12


@pytest.mark.asyncio
async def test_split_halves_do_not_inherit_the_repair_ids_of_the_wider_batch():
    schema = {"type": "object", "properties": {"decisions": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "verdict": {"type": "string"}},
        "required": ["id", "verdict"]}}}, "required": ["decisions"]}

    class Model:
        def __init__(self):
            self.asked = []

        async def generate(self, **request):
            payload = json.loads(request["prompt"])
            claimed = [row["id"] for row in payload["claims"]]
            self.asked.append((claimed, request["format"]["properties"]["decisions"]["items"]
                ["properties"]["id"].get("enum"), payload.get("protocol_errors")))
            if len(claimed) > 2:
                raise cut_off(5)
            return {"decisions": [{"id": row["id"], "verdict": "supported"} for row in payload["claims"]]}, charged(11)

    rows = [{"id": f"claim-{index}"} for index in range(4)]
    model = Model()
    response, usage = await generate_review_reply(
        model, system="核源", prompt=json.dumps({"claims": rows}), format=schema)
    assert [row["id"] for row in response["decisions"]] == [row["id"] for row in rows]
    assert model.asked[0] == ([row["id"] for row in rows], [row["id"] for row in rows], None)
    for claimed, enum, protocol_errors in model.asked[1:]:
        assert len(claimed) == 2 and enum == claimed and set(protocol_errors) == {"message"}
    assert usage.total_tokens == 15 + 33 + 33
