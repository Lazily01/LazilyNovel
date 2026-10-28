"""Bound secondary review replies to exact request IDs; never infer a match."""
from copy import deepcopy
import json

from src.extraction.diagnostics import record
from src.infra.llm_client import LlmUsage, LLMOutputTruncatedError


_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")
SPLIT_NOTE = ("上一次回复达到输出长度上限被截断，整批决定都不可用。"
              "本次只审核prompt列出这些条目，每条id恰好一次。")


def add_usage(total: LlmUsage, usage: LlmUsage | None) -> LlmUsage:
    if usage is not None:
        for field in _USAGE_FIELDS:
            setattr(total, field, getattr(total, field) + getattr(usage, field))
    return total


def reply_rows(response, key: str) -> list:
    rows = response.get(key) if isinstance(response, dict) else None
    return rows if isinstance(rows, list) else []


async def generate_split_on_truncation(llm, build_request, items, *, response_key):
    """One request covering `items`, re-asked in halves when the reply is cut off.

    A reply that reaches the output cap cannot be trusted, so every decision it
    was carrying is lost with it and the whole batch ends up unreviewed. Asking
    half the items at a time keeps each reply inside the cap while the caller
    still sees one answer set covering the batch it asked about.

    `build_request(subset, split=...)` returns the kwargs for one call about
    exactly that subset. It is told `split=True` when the subset is only part of
    a batch that was already refused, so a repair note written for the wider
    batch is not carried into a request that no longer covers it. A single item
    that still truncates is re-raised: nothing is left to split, and the
    caller's own handling stands.
    """
    return await _ask_in_halves(llm, build_request, items, response_key=response_key, split=False)


async def _ask_in_halves(llm, build_request, items, *, response_key, split):
    try:
        return await llm.generate(**build_request(items, split=split))
    except LLMOutputTruncatedError as error:
        if len(items) <= 1:
            raise
        half = len(items) // 2
        record("review.batch_split", size=len(items), response_key=response_key)
        total = add_usage(LlmUsage(), getattr(error, "usage", None))
        try:
            left, left_usage = await _ask_in_halves(
                llm, build_request, items[:half], response_key=response_key, split=True)
            add_usage(total, left_usage)
            right, right_usage = await _ask_in_halves(
                llm, build_request, items[half:], response_key=response_key, split=True)
            add_usage(total, right_usage)
        except Exception as failed:
            failed.usage = add_usage(total, getattr(failed, "usage", None))
            raise
        merged = dict(left) if isinstance(left, dict) else {}
        merged[response_key] = reply_rows(left, response_key) + reply_rows(right, response_key)
        return merged, total


async def generate_review_reply(llm, **request):
    payload = json.loads(request["prompt"])
    rows_key = "queries" if isinstance(payload.get("queries"), list) else "claims"
    rows = payload.get(rows_key) if isinstance(payload.get(rows_key), list) else []
    expected = [row["id"] for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)]
    shape = deepcopy(request.get("format") or {})
    arrays = [(key, value) for key, value in shape.get("properties", {}).items()
              if value.get("type") == "array" and "id" in value.get("items", {}).get("properties", {})]
    if not expected or len(expected) != len(set(expected)) or len(arrays) != 1:
        return await llm.generate(**request)
    key, array = arrays[0]
    required = set(array["items"].get("required", []))

    def build(subset, *, split=False):
        scoped = deepcopy(shape)
        scoped["properties"][key]["items"]["properties"]["id"]["enum"] = [row["id"] for row in subset]
        sub_payload = {**payload, rows_key: subset}
        if split:
            # The refusal was about size, not about the ids the wider attempt
            # returned, so its repair ids do not apply to this batch.
            sub_payload["protocol_errors"] = {"message": SPLIT_NOTE}
        return {**request, "format": scoped, "prompt": json.dumps(sub_payload, ensure_ascii=False)}

    total = LlmUsage()
    response = None
    for attempt in range(2):
        try:
            response, usage = await generate_split_on_truncation(llm, build, rows, response_key=key)
        except Exception as error:
            failed_usage = getattr(error, "usage", None)
            if failed_usage is not None:
                for field in _USAGE_FIELDS:
                    setattr(total, field, getattr(total, field) + getattr(failed_usage, field))
            error.usage = total
            raise
        for field in _USAGE_FIELDS:
            setattr(total, field, getattr(total, field) + getattr(usage, field))
        entries = response.get(key) if isinstance(response, dict) else None
        ids = [row.get("id") for row in entries if isinstance(row, dict)] if isinstance(entries, list) else []
        missing = [{"id": row.get("id"), "fields": sorted(required - set(row))}
                   for row in entries if isinstance(row, dict) and required - set(row)] if isinstance(entries, list) else []
        if (isinstance(entries, list) and len(ids) == len(entries) and all(isinstance(cid, str) for cid in ids) and set(ids) == set(expected)
                and len(ids) == len(set(ids)) and not missing):
            return response, total
        payload["protocol_errors"] = {"expected_ids": expected, "received_ids": ids,
            "missing_fields": missing,
            "message": "id逐字使用输入清单，不缩短哈希、不改名；每id恰好一次，所有required字段都填，未知可按schema用null"}
    # The caller retains ordinary field/source validation. Invalid responses
    # are returned unchanged so they remain pending, never self-certified.
    return response, total
