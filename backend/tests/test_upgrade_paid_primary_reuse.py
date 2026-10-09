"""Capability upgrades recover paid proposals without trusting old folds."""
import hashlib
from types import SimpleNamespace

import pytest

from src.db import chapter_fact_store, fact_revision_store
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ChapterFact
from src.services.analysis_service.pipeline import PipelineMixin


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [None, "source", "context", "current_version", "missing_original", "trace_source"])
async def test_upgrade_reuses_only_same_source_context_paid_original(monkeypatch, changed):
    body = "守卫和门外男人不是同一个人。"
    sha = hashlib.sha256(body.encode()).hexdigest()
    ctx = hashlib.sha256("前章上下文".encode()).hexdigest()
    primary = ChapterFact(novel_id="qa", chapter_id=1, source_digest=sha,
        characters=[{"name": "守卫"}, {"name": "门外男人"}]).model_dump()
    active = {**primary, "memory_contract_version": MEMORY_CONTRACT_VERSION - 1,
        "characters": [{"name": "守卫", "new_aliases": ["门外男人"]}]}
    if changed == "source":
        active["source_digest"] = "b" * 64
    if changed == "current_version":
        active["memory_contract_version"] = MEMORY_CONTRACT_VERSION
    trace = {"source_sha256": sha, "context_digest": "c" * 64 if changed == "context" else ctx,
        "stages": [{"stage": "source_grounding.input", "data": primary}]}
    if changed == "missing_original":
        trace["stages"] = []
    if changed == "trace_source":
        trace["source_sha256"] = "d" * 64
    async def stored(*_args):
        return {"fact": active}
    async def recorded(*_args):
        return {"source_digest": sha, "trace": trace}
    async def missing(*_args):
        return None
    async def context(*_args, **_kwargs):
        return "前章上下文"
    calls = []
    async def extract(**_kwargs):
        calls.append(True)
        return ChapterFact(novel_id="qa", chapter_id=1), LlmUsage(2, 1, 3), SimpleNamespace()
    monkeypatch.setattr(chapter_fact_store, "get_chapter_fact", stored)
    monkeypatch.setattr(chapter_fact_store, "get_extraction_trace", recorded)
    monkeypatch.setattr(fact_revision_store, "get_candidate", missing)
    service = PipelineMixin()
    service.context_builder = SimpleNamespace(build=context)
    service.extractor = SimpleNamespace(extract=extract)
    _, fact, usage, _ = await service._prefetch_extract("qa", 1, body, None, None,
        chapter_meta={"id": 700, "analysis_status": "pending", "error_type": None})
    if changed is None:
        assert not calls and usage.total_tokens == 0
        assert [c.name for c in fact.characters] == ["守卫", "门外男人"]
        assert fact.source_digest == sha
    else:
        assert calls == [True] and usage.total_tokens == 3
    assert len(active["characters"]) == 1  # Read-only recovery never edits history.
