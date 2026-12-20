"""Regression checks for chapters edited while analysis is running."""

from types import SimpleNamespace

import pytest

from src.db import chapter_store
from src.db import analysis_task_store, entity_dictionary_store, novel_store, world_structure_store
from src.db import chapter_fact_store
from src.services.analysis_service import pipeline as pipeline_module
from src.services.analysis_service.pipeline import PipelineMixin
from src.services.analysis_service.support import _chapter_content_matches


@pytest.fixture(autouse=True)
def no_active_fact_database(monkeypatch):
    async def missing(*_args, **_kwargs):
        return None
    monkeypatch.setattr(chapter_fact_store, "get_chapter_fact", missing)
    monkeypatch.setattr(chapter_fact_store, "get_extraction_trace", missing)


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
@pytest.mark.parametrize("initial_transport_failure", [False, True])
async def test_incomplete_semantic_review_preserves_candidate_and_never_auto_reextracts_or_commits(monkeypatch, initial_transport_failure):
    from src.models.chapter_fact import ChapterFact
    from src.infra.llm_client import LlmUsage
    from src.extraction.chapter_fact_extractor.types import ExtractionMeta
    from src.db import fact_revision_store
    primary_calls, review_calls, candidates, final_statuses = [], [], [], []
    chapter_status = {"status": "pending"}

    async def chapter(*_args):
        return {"id": 77, "chapter_num": 1, "content": "宁安坐在窗边。", "analysis_status": "pending", "title": "第一章", "is_excluded": False}

    async def no_result(*_args, **_kwargs):
        return None

    async def empty(*_args, **_kwargs):
        return []

    class Extractor:
        async def extract(self, **kwargs):
            primary_calls.append(kwargs)
            if initial_transport_failure and len(primary_calls) == 1:
                raise RuntimeError("temporary transport failure")
            return ChapterFact(novel_id="1", chapter_id=1), LlmUsage(10, 5, 15), ExtractionMeta()

        async def review_support(self, fact, body):
            review_calls.append(body)
            fact.memory_contract_version = 3
            fact.semantic_reviews = None
            return LlmUsage(3, 1, 4)

    async def keep_candidate(*args):
        candidates.append(args)
        return 9

    async def no_active_write(**kwargs):
        raise AssertionError("未完成复核不能覆盖旧活动事实")

    async def final_status(_id, status):
        final_statuses.append(status)
        return True

    async def update_chapter_status(_novel, _chapter, status, **_kwargs):
        chapter_status["status"] = status

    async def failed_chapters(*_args, **_kwargs):
        return [{"chapter_num": 1}] if chapter_status["status"] == "failed" else []

    async def unfinished_chapters(*_args, **_kwargs):
        return [{"chapter_num": 1, "analysis_status": chapter_status["status"]}]

    for name in ("update_task_progress", "append_timing_errors", "append_timing_warnings", "save_timing_summary"):
        if hasattr(analysis_task_store, name):monkeypatch.setattr(analysis_task_store, name, no_result)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", update_chapter_status)
    monkeypatch.setattr(analysis_task_store, "get_chapter_content", chapter)
    monkeypatch.setattr(chapter_store, "get_chapter_content", chapter)
    monkeypatch.setattr(analysis_task_store, "get_failed_chapters", failed_chapters)
    monkeypatch.setattr(analysis_task_store, "get_unfinished_chapters", unfinished_chapters)
    monkeypatch.setattr(analysis_task_store, "update_task_status", final_status)
    monkeypatch.setattr(analysis_task_store, "finalize_task_if_running", final_status)
    monkeypatch.setattr(chapter_fact_store, "insert_chapter_fact", no_active_write)
    monkeypatch.setattr(fact_revision_store, "save_candidate", keep_candidate)
    monkeypatch.setattr(pipeline_module, "_load_chapter_facts", empty)
    monkeypatch.setattr(world_structure_store, "load", no_result)
    monkeypatch.setattr(entity_dictionary_store, "get_all", empty)
    monkeypatch.setattr(novel_store, "get_novel", no_result)
    monkeypatch.setattr(pipeline_module.manager, "broadcast", no_result)
    monkeypatch.setattr(pipeline_module, "_is_cloud_endpoint", lambda: False)
    monkeypatch.setattr(pipeline_module, "_current_model_name", lambda: "qa-model")
    analysis = PipelineMixin()
    analysis.context_builder = SimpleNamespace(build=no_result)
    analysis.extractor = Extractor()
    analysis._task_signals = {}
    analysis._live_timing = {}
    analysis._broadcast_stage = no_result
    analysis._update_live_timing = lambda *_args: None
    await analysis._run_loop_inner("task", "1", 1, 1, force=True)
    assert len(primary_calls) == 1 + int(initial_transport_failure)
    assert len(review_calls) == 1 and len(candidates) == 1
    assert final_statuses[-1] == "completed_with_errors"
    assert candidates[0][2]["input_tokens"] == 13


@pytest.mark.asyncio
async def test_changed_prefetched_chapter_never_writes_old_fact(monkeypatch):
    reads = 0
    statuses = []
    messages = []
    final_statuses = []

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

    async def unfinished(*_args):
        return [{"chapter_num": 1, "analysis_status": "pending"}]

    async def final_status(_task, status):
        final_statuses.append(status)
        return True

    monkeypatch.setattr(analysis_task_store, "get_chapter_content", get_chapter)
    monkeypatch.setattr(chapter_store, "get_chapter_content", get_chapter)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", update_status)
    monkeypatch.setattr(analysis_task_store, "update_task_progress", no_result)
    monkeypatch.setattr(analysis_task_store, "get_failed_chapters", empty_list)
    monkeypatch.setattr(analysis_task_store, "get_unfinished_chapters", unfinished)
    monkeypatch.setattr(analysis_task_store, "append_timing_errors", no_result)
    monkeypatch.setattr(analysis_task_store, "update_task_status", final_status)
    monkeypatch.setattr(analysis_task_store, "finalize_task_if_running", final_status)
    monkeypatch.setattr(chapter_fact_store, "insert_chapter_fact", fail_insert)
    monkeypatch.setattr(pipeline_module, "_load_chapter_facts", empty_list)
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
    assert final_statuses == ["completed_with_errors"]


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
        if _args[-1] == failed_chapter and failed_chapter != run_chapter:
            return {"id": 8, "content": "此前的失败章节仍有正文", "analysis_status": "failed",
                    "title": "此前章节", "is_excluded": False}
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

    async def unfinished_chapters(_novel_id, start, end):
        rows = ([{"chapter_num": failed_chapter, "analysis_status": "failed"}]
                if start <= failed_chapter <= end else [])
        if status not in ("completed", "done") and start <= run_chapter <= end:
            rows.append({"chapter_num": run_chapter, "analysis_status": status})
        return rows

    async def record_final_status(_task_id, final_status):
        final_statuses.append(final_status)
        return True

    async def fail_extract(**_kwargs):
        raise AssertionError("跳过的章节不应调用模型")

    async def fail_insert(**_kwargs):
        raise AssertionError("跳过的章节不应写事实")

    monkeypatch.setattr(analysis_task_store, "get_chapter_content", get_chapter)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", no_result)
    monkeypatch.setattr(analysis_task_store, "update_task_progress", no_result)
    monkeypatch.setattr(analysis_task_store, "get_failed_chapters", unrelated_failed_chapter)
    monkeypatch.setattr(analysis_task_store, "get_unfinished_chapters", unfinished_chapters)
    monkeypatch.setattr(analysis_task_store, "update_task_status", record_final_status)
    monkeypatch.setattr(analysis_task_store, "finalize_task_if_running", record_final_status)
    async def valid_existing_facts(*_args, **kwargs):
        from src.models.chapter_fact import ChapterFact
        return ([ChapterFact(chapter_id=run_chapter, novel_id="1")]
            if status == "completed" and run_chapter <= kwargs.get("chapter_end", run_chapter) else [])

    monkeypatch.setattr(pipeline_module, "_load_chapter_facts", valid_existing_facts)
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
