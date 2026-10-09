"""Bounded, task-local snapshots of extraction transformations.

Only model results and fact data enter this record. Credentials, HTTP headers,
system prompts and connection configuration are never collected.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy

_current: ContextVar[dict | None] = ContextVar("extraction_diagnostics", default=None)
_MAX_BYTES = 2_000_000


def new_trace(novel_id: str, chapter: int, body: str, model: str) -> dict:
    return {"version": 1, "id": str(uuid.uuid4()), "novel_id": novel_id,
            "chapter": chapter, "source_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "model": model, "stages": [], "bytes": 0, "incomplete": False}


@contextmanager
def recording(trace: dict | None):
    token = _current.set(trace)
    try:
        yield trace
    finally:
        _current.reset(token)


def record(stage: str, value=None, **details) -> None:
    trace = _current.get()
    if trace is None:
        return
    entry = {"stage": stage, **details}
    if value is not None:
        data = value.model_dump(mode="json") if hasattr(value, "model_dump") else deepcopy(value)
        encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode()
        entry["sha256"] = hashlib.sha256(encoded).hexdigest()
        if trace["bytes"] + len(encoded) <= _MAX_BYTES:
            entry["data"] = json.loads(encoded)
            trace["bytes"] += len(encoded)
        else:
            entry["omitted"] = "diagnostic_size_limit"
            trace["incomplete"] = True
    trace["stages"].append(entry)
