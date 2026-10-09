"""Bound secondary review replies to exact request IDs; never infer a match."""
from copy import deepcopy
import json

from src.infra.llm_client import LlmUsage


async def generate_review_reply(llm, **request):
    payload = json.loads(request["prompt"])
    rows = payload.get("queries", payload.get("claims", []))
    expected = [row["id"] for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)]
    shape = deepcopy(request.get("format") or {})
    arrays = [(key, value) for key, value in shape.get("properties", {}).items()
              if value.get("type") == "array" and "id" in value.get("items", {}).get("properties", {})]
    if not expected or len(expected) != len(set(expected)) or len(arrays) != 1:
        return await llm.generate(**request)
    key, array = arrays[0]
    item_shape = array["items"]
    item_shape["properties"]["id"]["enum"] = expected
    required = set(item_shape.get("required", []))
    total = LlmUsage()
    response = None
    for attempt in range(2):
        try:
            response, usage = await llm.generate(**{**request, "format": shape,
                "prompt": json.dumps(payload, ensure_ascii=False)})
        except Exception as error:
            failed_usage = getattr(error, "usage", None)
            if failed_usage is not None:
                for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    setattr(total, field, getattr(total, field) + getattr(failed_usage, field))
            error.usage = total
            raise
        for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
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
