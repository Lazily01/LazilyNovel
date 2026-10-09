"""Snapshots stay immutable and cannot mix concurrent chapter runs."""
import asyncio

import pytest

from src.extraction.diagnostics import new_trace, recording, record


@pytest.mark.asyncio
async def test_simultaneous_tasks_keep_their_own_source_and_snapshots():
    async def run(number):
        trace = new_trace("qa", number, f"source-{number}", "test")
        raw = {"characters": [{"name": f"actor-{number}"}]}
        with recording(trace):
            record("primary.result", raw)
            await asyncio.sleep(0)
            raw["characters"][0]["name"] = f"canonical-{number}"
            record("validator.output", raw)
        return trace
    first, second = await asyncio.gather(run(1), run(2))
    assert first["source_sha256"] != second["source_sha256"]
    assert first["stages"][0]["data"]["characters"][0]["name"] == "actor-1"
    assert first["stages"][1]["data"]["characters"][0]["name"] == "canonical-1"
    assert second["stages"][0]["data"]["characters"][0]["name"] == "actor-2"
    assert len(first["stages"]) == len(second["stages"]) == 2


def test_oversized_diagnostics_mark_omission_without_dropping_the_fact(monkeypatch):
    from src.extraction import diagnostics
    monkeypatch.setattr(diagnostics, "_MAX_BYTES", 5)
    trace = new_trace("qa", 1, "source", "test")
    value = {"characters": [{"name": "沈宁"}]}
    with recording(trace):
        record("primary.result", value)
    assert trace["incomplete"]
    assert trace["stages"][0]["omitted"] == "diagnostic_size_limit"
    assert value == {"characters": [{"name": "沈宁"}]}
