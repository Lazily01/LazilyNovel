"""分析阶段超时：任何上游挂住都必须变成可重试错误，不能永久 running。"""
from __future__ import annotations

import asyncio

import pytest

from src.extraction.chapter_fact_extractor import ExtractionError
from src.services.analysis_service import pipeline as pipeline_module
from src.services.analysis_service.pipeline import PipelineMixin


@pytest.mark.asyncio
async def test_run_stage_timeout_is_retryable_extraction_error():
    async def hanging():
        await asyncio.sleep(5)

    with pytest.raises(ExtractionError) as exc:
        await PipelineMixin._run_stage(
            "复核原文支持", hanging(), 0.01, novel_id="1", chapter_num=1,
        )
    assert exc.value.error_type == "stage_timeout"
    assert "超时" in str(exc.value)


@pytest.mark.asyncio
async def test_vector_timeout_degrades_to_warning(monkeypatch):
    async def hanging(*_args, **_kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(PipelineMixin, "_ensure_fact_vectors", hanging)
    monkeypatch.setattr(pipeline_module, "_EMBED_TIMEOUT_S", 0.01)
    warning = await PipelineMixin()._ensure_fact_vectors_bounded("1", 1, object())
    assert warning["error_type"] == "embedding_timeout"
    assert warning["chapter"] == 1
