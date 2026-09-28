"""Regression checks for chapters edited while analysis is running."""

from types import SimpleNamespace

import pytest

from src.db import chapter_store
from src.db import analysis_task_store, entity_dictionary_store, novel_store, world_structure_store
from src.db import chapter_fact_store
from src.services.analysis_service import pipeline as pipeline_module
from src.services.analysis_service.pipeline import PipelineMixin
from src.services.analysis_service.support import _chapter_content_matches


@pytest.mark.asyncio
async def test_only_current_non_excluded_chapter_content_can_be_saved(monkeypatch):
    current = {"content": "新正文", "is_excluded": 0}

    async def get_chapter(_novel_id, _chapter_num):
        return current

    monkeypatch.setattr(chapter_store, "get_chapter_content", get_chapter)
    assert await _chapter_content_matches("1", 1, "新正文")
    assert not await _chapter_content_matches("1", 1, "旧正文")

    current = {"content": "新正文", "is_excluded": 1}
    assert not await _chapter_content_matches("1", 1, "新正文")
    current = None
    assert not await _chapter_content_matches("1", 1, "新正文")


@pytest.mark.asyncio
async def test_prefetch_keeps_the_exact_text_sent_to_the_model():
    seen = {}

    async def build(*_args, **_kwargs):
        return "context"

    async def extract(**kwargs):
        seen.update(kwargs)
        return "fact", "usage", "meta"

    pipeline = PipelineMixin()
    pipeline.context_builder = SimpleNamespace(build=build)
    pipeline.extractor = SimpleNamespace(extract=extract)

    result = await pipeline._prefetch_extract("1", 2, "旧正文", None, None)
    assert seen["chapter_text"] == "旧正文"
    assert result == ("旧正文", "fact", "usage", "meta")


@pytest.mark.asyncio
async def test_changed_prefetched_chapter_never_writes_old_fact(monkeypatch):
    reads = 0
    statuses = []
    messages = []

    async def get_chapter(_novel_id, _chapter_num):
        nonlocal reads
        reads += 1
        return {
            "id": 7,
            "content": "旧正文" if reads <= 2 else "新正文",
            "analysis_status": "pending",
            "is_excluded": 0,
            "title": "第一章",
        }

    async def extract(**_kwargs):
        return "old fact", SimpleNamespace(prompt_tokens=1, completion_tokens=1), SimpleNamespace(
            is_truncated=False, segment_count=1
        )

    async def no_result(*_args, **_kwargs):
        return None

    async def empty_list(*_args, **_kwargs):
        return []

    async def update_status(*args, **_kwargs):
        statuses.append(args)

    async def broadcast(_novel_id, message):
        messages.append(message)

    async def fail_insert(**_kwargs):
        raise AssertionError("过期事实不应写库")

    monkeypatch.setattr(analysis_task_store, "get_chapter_content", get_chapter)
    monkeypatch.setattr(chapter_store, "get_chapter_content", get_chapter)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", update_status)
    monkeypatch.setattr(analysis_task_store, "update_task_progress", no_result)
    monkeypatch.setattr(analysis_task_store, "get_failed_chapters", empty_list)
    monkeypatch.setattr(analysis_task_store, "update_task_status", no_result)
    monkeypatch.setattr(chapter_fact_store, "insert_chapter_fact", fail_insert)
    monkeypatch.setattr(world_structure_store, "load", no_result)
    monkeypatch.setattr(entity_dictionary_store, "get_all", empty_list)
    monkeypatch.setattr(novel_store, "get_novel", no_result)
    monkeypatch.setattr(pipeline_module.manager, "broadcast", broadcast)
    monkeypatch.setattr(pipeline_module, "_is_cloud_endpoint", lambda: False)

    analysis = PipelineMixin()
    analysis.context_builder = SimpleNamespace(build=no_result)
    analysis.extractor = SimpleNamespace(extract=extract)
    analysis._task_signals = {}
    analysis._live_timing = {}

    async def broadcast_stage(*_args):
        pass

    analysis._broadcast_stage = broadcast_stage
    await analysis._run_loop_inner("task", "1", 1, 1, force=True)

    assert ("1", 1, "pending") in statuses
    assert any(m.get("type") == "progress" and m.get("done") == 1 for m in messages)
    assert not any(m.get("status") == "completed" and m.get("chapter") == 1 for m in messages)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("run_chapter", "task_start", "failed_chapter", "expected_status"),
    [
        (1, 1, 2, "completed"),
        (2, 1, 1, "completed_with_errors"),
    ],
)
@pytest.mark.parametrize(
    ("content", "status", "title", "excluded"),
    [
        ("", "pending", "第一章", 0),
        ("正文", "completed", "第一章", 0),
        ("正文", "pending", "后记", 0),
        ("正文", "pending", "第一章", 1),
    ],
)
async def test_skipped_chapters_do_not_start_prefetch(
    monkeypatch, content, status, title, excluded,
    run_chapter, task_start, failed_chapter, expected_status,
):
    final_statuses = []

    async def get_chapter(*_args):
        return {
            "id": 7, "content": content, "analysis_status": status,
            "title": title, "is_excluded": excluded,
        }

    async def no_result(*_args, **_kwargs):
        return None

    async def empty_list(*_args, **_kwargs):
        return []

    async def unrelated_failed_chapter(*_args, **_kwargs):
        return [{"chapter_num": failed_chapter, "analysis_error": "先前任务失败"}]

    async def record_final_status(_task_id, final_status):
        final_statuses.append(final_status)

    async def fail_extract(**_kwargs):
        raise AssertionError("跳过的章节不应调用模型")

    async def fail_insert(**_kwargs):
        raise AssertionError("跳过的章节不应写事实")

    monkeypatch.setattr(analysis_task_store, "get_chapter_content", get_chapter)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", no_result)
    monkeypatch.setattr(analysis_task_store, "update_task_progress", no_result)
    monkeypatch.setattr(analysis_task_store, "get_failed_chapters", unrelated_failed_chapter)
    monkeypatch.setattr(analysis_task_store, "update_task_status", record_final_status)
    monkeypatch.setattr(chapter_fact_store, "get_all_chapter_facts", empty_list)
    monkeypatch.setattr(chapter_fact_store, "insert_chapter_fact", fail_insert)
    monkeypatch.setattr(world_structure_store, "load", no_result)
    monkeypatch.setattr(entity_dictionary_store, "get_all", empty_list)
    monkeypatch.setattr(novel_store, "get_novel", no_result)
    monkeypatch.setattr(pipeline_module.manager, "broadcast", no_result)
    monkeypatch.setattr(pipeline_module, "_is_cloud_endpoint", lambda: False)

    analysis = PipelineMixin()
    analysis.context_builder = SimpleNamespace(build=no_result)
    analysis.extractor = SimpleNamespace(extract=fail_extract)
    analysis._task_signals = {}
    analysis._live_timing = {}
    analysis._broadcast_stage = no_result
    await analysis._run_loop_inner(
        "task", "1", run_chapter, run_chapter, task_chapter_start=task_start,
    )
    assert final_statuses == [expected_status]
