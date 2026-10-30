"""Analysis preserves chapter causality and gives retries the normal save path."""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest


@pytest.fixture
def pipeline_harness(monkeypatch):
    from src.db import analysis_task_store, chapter_fact_store, entity_dictionary_store, novel_store, world_structure_store, fact_revision_store
    from src.extraction.chapter_fact_extractor import ExtractionError
    from src.models.chapter_fact import ChapterFact, CharacterFact
    from src.services.analysis_service import pipeline as module

    state = SimpleNamespace(
        messages=[], persisted=[], contexts=[], indexed=[], monthly=[],
        initial=[], committed=[], statuses={}, attempts={}, resolve_calls=[],
        retry_first=False, cloud=False, chapter_end=2,
        status_details=[], vector_ready={}, rebuilt=[], timings=[],
    )

    async def no_result(*_args, **_kwargs):
        return None

    async def empty_list(*_args, **_kwargs):
        return []

    async def load_facts(_novel_id, *, chapter_end=None):
        return [fact for fact in state.initial if chapter_end is None or fact.chapter_id <= chapter_end]

    async def get_chapter(_novel_id, number):
        return {"id": 700 + number, "chapter_num": number,
            "content": f"第{number}章正文足够提取。", "title": f"第{number}章",
            "analysis_status": state.statuses.get(number, "pending"), "is_excluded": False}

    async def set_status(_novel_id, number, status, **_kwargs):
        state.statuses[number] = status
        state.status_details.append({"chapter": number, "status": status, **_kwargs})

    async def failed_chapters(_novel_id):
        return [{"chapter_num": number} for number, status in state.statuses.items() if status == "failed"]

    async def unfinished_chapters(_novel_id, start, end):
        return [{"chapter_num": number, "analysis_status": status, "title": f"第{number}章"}
                for number, status in state.statuses.items()
                if start <= number <= end and status not in ("completed", "done")]

    async def build_context(_novel_id, number, **_kwargs):
        state.contexts.append((number, list(state.committed)))
        return "通用前章上下文"

    async def extract(**kwargs):
        number = kwargs["chapter_id"]
        state.attempts[number] = state.attempts.get(number, 0) + 1
        if state.retry_first and state.attempts[number] == 1:
            raise ExtractionError("第一轮结构化失败")
        fact = ChapterFact(chapter_id=number, novel_id="test",
            characters=[CharacterFact(name=f"人物{number}")])
        return (fact, SimpleNamespace(prompt_tokens=2, completion_tokens=3),
            SimpleNamespace(is_truncated=False, segment_count=3))

    async def insert_fact(**kwargs):
        state.persisted.append(kwargs)
        state.committed.append(kwargs["fact"].chapter_id)
        state.initial = sorted([fact for fact in state.initial if fact.chapter_id != kwargs["fact"].chapter_id]
            + [kwargs["fact"]], key=lambda fact: fact.chapter_id)
        return True

    async def broadcast(_novel_id, message):
        state.messages.append(copy.deepcopy(message))

    async def monthly_usage(*args):
        state.monthly.append(args)
        return {"cny": sum(call[1] for call in state.monthly)}

    async def index_chapter(*args):
        state.indexed.append(("chapter", args))

    async def index_entities(*args):
        state.indexed.append(("entities", args))
        state.vector_ready[args[1]] = copy.deepcopy(args[2])

    async def vectors_cover(_novel_id, number, _digest, data):
        return state.vector_ready.get(number) == data

    async def rebuild(novel_id, *, chapter_start, chapter_end=None):
        state.rebuilt.append((novel_id, chapter_start, chapter_end))
        for fact in state.initial:
            if chapter_start <= fact.chapter_id <= (chapter_end or fact.chapter_id):
                data = fact.model_dump()
                await index_chapter(novel_id, fact.chapter_id,
                    f"第{fact.chapter_id}章正文足够提取。", "summary")
                await index_entities(novel_id, fact.chapter_id, data)
        return {"indexed_chapters": 1, "skipped_unverified_chapters": 0}

    async def save_timing(_task_id, data):
        state.timings.append(data)

    class Resolver:
        def load_from_entity_dictionary(self, _entries):
            pass

        def resolve(self, fact):
            state.resolve_calls.append(fact.chapter_id)
            return fact

        def accumulate_from_chapter(self, _fact):
            pass

    monkeypatch.setattr(module, "_load_chapter_facts", load_facts)
    monkeypatch.setattr(fact_revision_store, "get_candidate", no_result)
    monkeypatch.setattr(module, "_is_cloud_endpoint", lambda: state.cloud)
    monkeypatch.setattr(module, "_current_model_name", lambda: "test-model")
    monkeypatch.setattr(module, "_chapter_content_matches", lambda *_args: _true())
    monkeypatch.setattr(module, "get_pricing", lambda _model: (1.0, 2.0))
    monkeypatch.setattr(module, "get_monthly_usage", lambda: _value({"cny": 0}))
    monkeypatch.setattr(module, "get_monthly_budget", lambda: _value(999))
    monkeypatch.setattr(module, "add_monthly_usage", monthly_usage)
    monkeypatch.setattr(module, "NameResolver", Resolver)
    monkeypatch.setattr(module.manager, "broadcast", broadcast)
    monkeypatch.setattr(analysis_task_store, "get_chapter_content", get_chapter)
    monkeypatch.setattr(analysis_task_store, "update_chapter_analysis_status", set_status)
    monkeypatch.setattr(analysis_task_store, "get_failed_chapters", failed_chapters)
    monkeypatch.setattr(analysis_task_store, "get_unfinished_chapters", unfinished_chapters)
    for name in ("update_task_progress", "update_task_status", "save_timing_summary", "append_timing_errors"):
        monkeypatch.setattr(analysis_task_store, name, no_result)
    monkeypatch.setattr(analysis_task_store, "finalize_task_if_running", lambda *_args: _true())
    monkeypatch.setattr(analysis_task_store, "save_timing_summary", save_timing)
    monkeypatch.setattr(chapter_fact_store, "insert_chapter_fact", insert_fact)
    monkeypatch.setattr(chapter_fact_store, "get_chapter_fact", no_result)
    monkeypatch.setattr(chapter_fact_store, "get_extraction_trace", no_result)
    monkeypatch.setattr(world_structure_store, "load", no_result)
    monkeypatch.setattr(entity_dictionary_store, "get_all", empty_list)
    monkeypatch.setattr(novel_store, "get_novel", no_result)
    monkeypatch.setattr(module.embedding_service, "index_chapter", index_chapter)
    monkeypatch.setattr(module.embedding_service, "index_entities_from_fact", index_entities)
    monkeypatch.setattr(module.embedding_service, "vectors_cover_fact", vectors_cover)
    monkeypatch.setattr(module.embedding_service, "rebuild_vectors_from_facts", rebuild)

    analysis = module.PipelineMixin()
    analysis.context_builder = SimpleNamespace(build=build_context)
    analysis.extractor = SimpleNamespace(extract=extract)
    analysis._task_signals = {}
    analysis._live_timing = {}
    analysis._retry_progress = {}
    analysis._broadcast_stage = no_result
    analysis._update_live_timing = lambda *_args: None
    state.analysis = analysis
    return state


async def _value(value):
    return value


async def _true():
    return True


async def test_next_chapter_context_waits_for_previous_fact_commit(pipeline_harness):
    state = pipeline_harness
    await state.analysis._run_loop_inner("task", "test", 1, 2, force=True)
    assert state.contexts == [(1, []), (2, [1])]
    assert state.committed == [1, 2]
    assert all(row["expected_content"] == f"第{row['fact'].chapter_id}章正文足够提取。"
        for row in state.persisted)
    from src.services.foreshadowing_service import source_digest
    assert all(row["fact"].source_digest == source_digest(row["expected_content"])
        for row in state.persisted)


@pytest.mark.parametrize("retry_first", [False, True])
async def test_replacement_counts_once_and_retry_indexes_with_meta_and_cost(pipeline_harness, retry_first):
    from src.models.chapter_fact import ChapterFact, CharacterFact

    state = pipeline_harness
    state.initial = [ChapterFact(chapter_id=2, novel_id="test",
        characters=[CharacterFact(name="旧人物"), CharacterFact(name="旧人物乙")])]
    state.retry_first = retry_first
    state.cloud = True
    await state.analysis._run_loop_inner("task", "test", 2, 2)
    assert state.messages[0]["stats"]["entities"] == 2
    final = next(message for message in reversed(state.messages) if message["type"] == "task_status")
    assert final["status"] == "completed"
    assert final["stats"]["entities"] == 1
    assert state.resolve_calls == [2]
    assert [kind for kind, _ in state.indexed] == ["chapter", "entities"]
    from src.services.foreshadowing_service import source_digest
    entity_payload = state.indexed[1][1][2]
    assert entity_payload["source_digest"] == source_digest(state.persisted[0]["expected_content"])
    assert state.persisted[0]["segment_count"] == 3
    assert state.persisted[0]["is_truncated"] is False
    assert state.persisted[0]["cost_usd"] == 0.000008
    assert len(state.monthly) == 1
    assert final["cost"]["total_input_tokens"] == 2
    assert final["cost"]["total_output_tokens"] == 3


@pytest.mark.parametrize("source_changes", [False, True])
async def test_synopsis_uses_ordered_valid_prose_facts_and_rechecks_changes(pipeline_harness, monkeypatch, source_changes):
    from src.db import novel_store
    from src.extraction import synopsis_generator
    from src.models.chapter_fact import ChapterFact, CharacterFact, EventFact
    from src.services.analysis_service import pipeline as module

    state = pipeline_harness
    state.statuses[2] = "completed"
    state.initial = [
        ChapterFact(chapter_id=0, novel_id="test",
            events=[EventFact(summary="尚未写出的规划", type="其他")]),
        ChapterFact(chapter_id=1, novel_id="test", characters=[CharacterFact(name="角色乙")],
            events=[EventFact(summary="前章发生的事", type="其他")]),
        ChapterFact(chapter_id=2, novel_id="test", characters=[CharacterFact(name="角色甲")],
            events=[EventFact(summary="后章发生的事", type="其他")]),
    ]
    state.analysis.extractor.llm = object()
    calls, saved = [], []
    novel = SimpleNamespace(synopsis=None)

    class Generator:
        def __init__(self, *, llm):
            pass

        async def generate(self, **kwargs):
            calls.append(kwargs)
            if source_changes:
                state.initial = state.initial[:-1]  # reader filtered an edited source
            return "由当前正文生成的简介"

    class Writer:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def get(self, *_args):
            return novel

        async def commit(self):
            saved.append(novel.synopsis)

    monkeypatch.setattr(synopsis_generator, "SynopsisGenerator", Generator)
    monkeypatch.setattr(novel_store, "get_novel", lambda *_args: _value({"title": "测试", "synopsis": None}))
    monkeypatch.setattr(module, "async_session", Writer)
    await state.analysis._run_loop_inner("task", "test", 2, 2)
    assert calls[0]["high_importance_events"] == ["前章发生的事", "后章发生的事"]
    assert calls[0]["main_characters"] == ["角色乙", "角色甲"]
    assert saved == ([] if source_changes else ["由当前正文生成的简介"])


async def test_no_verified_prose_does_not_generate_an_invented_synopsis(pipeline_harness, monkeypatch):
    from src.db import novel_store
    from src.extraction import synopsis_generator

    state = pipeline_harness
    state.statuses[2] = "completed"
    calls = []

    class Generator:
        def __init__(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(synopsis_generator, "SynopsisGenerator", Generator)
    monkeypatch.setattr(novel_store, "get_novel", lambda *_args: _value({"title": "测试", "synopsis": None}))
    await state.analysis._run_loop_inner("task", "test", 2, 2)
    assert calls == []


async def test_completed_status_without_current_fact_is_reextracted(pipeline_harness):
    state = pipeline_harness
    state.statuses[2] = "completed"
    await state.analysis._run_loop_inner("task", "test", 2, 2)
    assert state.attempts == {2: 1}
    assert state.committed == [2]


async def test_retry_alias_resolution_cannot_learn_identity_from_later_chapters(pipeline_harness, monkeypatch):
    from src.extraction.chapter_fact_extractor import ExtractionError
    from src.extraction.name_resolver import NameResolver
    from src.models.chapter_fact import ChapterFact, CharacterFact
    from src.services.analysis_service import pipeline as module

    state = pipeline_harness
    state.initial = [ChapterFact(chapter_id=0, novel_id="test",
        characters=[CharacterFact(name="正式角色", new_aliases=["小明"])])]

    async def extract(**kwargs):
        number = kwargs["chapter_id"]
        state.attempts[number] = state.attempts.get(number, 0) + 1
        if number == 1 and state.attempts[number] == 1:
            raise ExtractionError("第一章首次失败")
        character = (CharacterFact(name="小明") if number == 1 else
            CharacterFact(name="未来身份", new_aliases=["小明"]) if number == 3 else
            CharacterFact(name="另一角色"))
        return (ChapterFact(chapter_id=number, novel_id="test", characters=[character]),
            SimpleNamespace(prompt_tokens=2, completion_tokens=3),
            SimpleNamespace(is_truncated=False, segment_count=1))

    monkeypatch.setattr(module, "NameResolver", NameResolver)
    state.analysis.extractor.extract = extract
    await state.analysis._run_loop_inner("task", "test", 1, 3, force=True)
    assert state.committed == [2, 3, 1]
    assert state.persisted[-1]["fact"].characters[0].name == "正式角色"


@pytest.mark.parametrize("retry_first", [False, True])
async def test_resume_inherits_aliases_only_from_valid_preceding_chapters(pipeline_harness, monkeypatch, retry_first):
    from src.extraction.chapter_fact_extractor import ExtractionError
    from src.extraction.name_resolver import NameResolver
    from src.models.chapter_fact import ChapterFact, CharacterFact
    from src.services.analysis_service import pipeline as module

    state = pipeline_harness
    state.initial = [
        ChapterFact(chapter_id=1, novel_id="test", characters=[CharacterFact(name="正式角色", new_aliases=["小明"])]),
        ChapterFact(chapter_id=3, novel_id="test", characters=[CharacterFact(name="未来身份", new_aliases=["小明"])]),
    ]

    async def extract(**kwargs):
        state.attempts[2] = state.attempts.get(2, 0) + 1
        if retry_first and state.attempts[2] == 1:
            raise ExtractionError("先失败一次")
        return (ChapterFact(chapter_id=2, novel_id="test", characters=[CharacterFact(name="小明")]),
            SimpleNamespace(prompt_tokens=2, completion_tokens=3),
            SimpleNamespace(is_truncated=False, segment_count=1))

    monkeypatch.setattr(module, "NameResolver", NameResolver)
    state.analysis.extractor.extract = extract
    await state.analysis._run_loop_inner("task", "test", 2, 2)
    assert state.persisted[0]["fact"].characters[0].name == "正式角色"


async def test_sparse_retry_only_calls_targets_and_inherits_gap_aliases(pipeline_harness, monkeypatch):
    from src.extraction.name_resolver import NameResolver
    from src.models.chapter_fact import ChapterFact, CharacterFact
    from src.services.analysis_service import pipeline as module
    from src.services.foreshadowing_service import source_digest

    state = pipeline_harness
    state.statuses = {1: "completed", 2: "pending", 3: "failed"}
    state.initial = [
        ChapterFact(chapter_id=1, novel_id="test", source_digest=source_digest("第1章正文足够提取。"),
            characters=[CharacterFact(name="第一角色")]),
        ChapterFact(chapter_id=2, novel_id="test", characters=[CharacterFact(name="间隔章正式名", new_aliases=["小明"])]),
    ]
    async def extract(**kwargs):
        state.attempts[kwargs["chapter_id"]] = 1
        return (ChapterFact(chapter_id=kwargs["chapter_id"], novel_id="test", characters=[CharacterFact(name="小明")]),
            SimpleNamespace(prompt_tokens=2, completion_tokens=3),
            SimpleNamespace(is_truncated=False, segment_count=1))
    async def task(*_args):
        return {"status": "completed"}
    monkeypatch.setattr(module, "NameResolver", NameResolver)
    monkeypatch.setattr(module.analysis_task_store, "get_task", task)
    state.analysis._active_loops = set()
    state.analysis.extractor.extract = extract
    await state.analysis._run_loop("task", "test", 1, 3, target_chapters=[1, 3])
    assert state.attempts == {3: 1}
    assert state.persisted[0]["fact"].characters[0].name == "间隔章正式名"
    assert state.persisted[0]["task_id"] == "task"
    progress = [m for m in state.messages if m["type"] == "retry_progress"]
    assert [(m["chapter"], m["done"], m["total"]) for m in progress] == [(1, 0, 2), (3, 1, 2)]
    done = next(m for m in state.messages if m["type"] == "retry_done")
    assert (done["total"], done["succeeded"], done["failed"]) == (2, 2, 0)


async def test_missing_prefetch_probe_still_reuses_source_and_context_matched_paid_candidate(pipeline_harness, monkeypatch):
    import hashlib
    from src.db import fact_revision_store
    from src.models.chapter_fact import ChapterFact
    from src.services.analysis_service import pipeline as module

    state = pipeline_harness
    original_read = module.analysis_task_store.get_chapter_content
    reads = 0

    async def transient_read(*args):
        nonlocal reads
        reads += 1
        if reads == 1:
            raise RuntimeError("temporary read failure during prefetch probe")
        row = await original_read(*args)
        row["analysis_status"] = "pending"
        row["error_type"] = "semantic_review"
        return row

    async def candidate(*_args):
        body = "第1章正文足够提取。"
        return {"fact_json": ChapterFact(novel_id="test", chapter_id=1,
                    source_digest=hashlib.sha256(body.encode()).hexdigest()).model_dump(),
                "context_digest": hashlib.sha256("通用前章上下文".encode()).hexdigest()}

    async def forbid_primary(**_kwargs):
        raise AssertionError("预取探测失败不能绕过付费候选复用")

    monkeypatch.setattr(module.analysis_task_store, "get_chapter_content", transient_read)
    monkeypatch.setattr(fact_revision_store, "get_candidate", candidate)
    state.analysis.extractor.extract = forbid_primary
    await state.analysis._run_loop_inner("task", "test", 1, 1, force=True)
    assert state.committed == [1]
    assert state.persisted[0]["input_tokens"] == 0


async def test_paid_failed_attempt_is_included_once_before_automatic_retry_success(pipeline_harness):
    from src.extraction.chapter_fact_extractor import ExtractionError
    from src.infra.llm_client import LlmUsage
    from src.models.chapter_fact import ChapterFact

    state = pipeline_harness
    state.cloud = True
    attempts = 0

    async def extract(**kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            error = ExtractionError("paid parse failure")
            error.usage = LlmUsage(7, 2, 9)
            raise error
        return ChapterFact(novel_id="test", chapter_id=kwargs["chapter_id"]), LlmUsage(3, 1, 4), SimpleNamespace(
            is_truncated=False, segment_count=1)

    state.analysis.extractor.extract = extract
    await state.analysis._run_loop_inner("task", "test", 1, 1, force=True)
    assert attempts == 2 and state.committed == [1]
    assert sum(row[2] for row in state.monthly) == 10
    assert sum(row[3] for row in state.monthly) == 3


@pytest.mark.parametrize("targets", [[0, 3], [1, 4], [True, 3], ["1", 3]])
async def test_retry_targets_cannot_escape_owner_task_range(pipeline_harness, targets):
    with pytest.raises(ValueError, match="Invalid retry chapter selection"):
        await pipeline_harness.analysis._run_loop_inner("task", "test", 1, 3, target_chapters=targets)
    assert pipeline_harness.attempts == {}


@pytest.mark.parametrize("retry_first", [False, True])
async def test_embedding_dimension_failure_keeps_text_complete_without_recharge(pipeline_harness, monkeypatch, retry_first):
    from src.services.analysis_service import pipeline as module
    state = pipeline_harness
    state.retry_first = retry_first
    async def incompatible(*_args, **_kwargs):
        raise module.embedding_service.EmbeddingDimensionError("1024维索引不接受768维向量")
    monkeypatch.setattr(module.embedding_service, "index_chapter", incompatible)
    await state.analysis._run_loop_inner("task", "test", 1, 1, force=True)
    assert state.attempts == {1: 2 if retry_first else 1}
    assert state.statuses[1] == "completed"
    assert len(state.persisted) == 1
    assert state.timings[-1]["warnings"][0]["error_type"] == "embedding_dimension"
    assert state.status_details[-1]["error_type"] == "embedding_dimension"
    assert any(m.get("embedding_warning") for m in state.messages if m["type"] == "chapter_done")
    assert next(m for m in reversed(state.messages) if m["type"] == "task_status")["status"] == "completed"


async def test_completed_source_rebuilds_missing_vectors_once_without_text_calls(pipeline_harness):
    from src.models.chapter_fact import ChapterFact, CharacterFact
    from src.services.foreshadowing_service import source_digest
    state = pipeline_harness
    state.initial = [ChapterFact(chapter_id=1, novel_id="test", source_digest=source_digest("第1章正文足够提取。"),
        characters=[CharacterFact(name="已完成角色")])]
    state.statuses[1] = "completed"
    await state.analysis._run_loop_inner("vector-job", "test", 1, 1)
    assert state.attempts == {}
    assert state.rebuilt == [("test", 1, 1)]
    await state.analysis._run_loop_inner("again", "test", 1, 1)
    assert state.attempts == {}
    assert state.rebuilt == [("test", 1, 1)]


async def test_completed_source_vector_failure_is_diagnostic_not_text_failure(pipeline_harness, monkeypatch):
    from src.models.chapter_fact import ChapterFact
    from src.services.analysis_service import pipeline as module
    from src.services.foreshadowing_service import source_digest
    state = pipeline_harness
    state.initial = [ChapterFact(chapter_id=1, novel_id="test", source_digest=source_digest("第1章正文足够提取。"))]
    state.statuses[1] = "completed"
    async def fail_index(*_args, **_kwargs):
        raise module.embedding_service.EmbeddingDimensionError("向量维度配置错误")
    monkeypatch.setattr(module.embedding_service, "rebuild_vectors_from_facts", fail_index)
    await state.analysis._run_loop_inner("job", "test", 1, 1)
    assert state.attempts == {}
    assert state.statuses[1] == "completed"
    assert state.timings[-1]["warnings"][0]["error_type"] == "embedding_dimension"


async def test_body_changed_while_indexing_cannot_mark_old_fact_as_current(pipeline_harness, monkeypatch):
    from src.services.analysis_service import pipeline as module
    state = pipeline_harness
    changed = False
    async def check_body(*_args):
        return not changed
    async def editing_index(*_args, **_kwargs):
        nonlocal changed
        changed = True
    monkeypatch.setattr(module, "_chapter_content_matches", check_body)
    monkeypatch.setattr(module.embedding_service, "index_entities_from_fact", editing_index)
    await state.analysis._run_loop_inner("job", "test", 1, 1, force=True)
    assert state.attempts == {1: 1}
    assert state.statuses[1] == "pending"


async def test_non_key_chapter_skips_grounding_and_marks_light(pipeline_harness):
    """分层抽取：非关键章不跑 grounding，事实标记为 light 但仍落库。"""
    from types import SimpleNamespace

    from src.models.chapter_fact import ChapterFact, CharacterFact

    state = pipeline_harness
    state.statuses = {1: "completed", 3: "completed"}
    state.initial = [
        ChapterFact(chapter_id=1, novel_id="test", characters=[CharacterFact(name="甲")]),
        ChapterFact(chapter_id=3, novel_id="test", characters=[CharacterFact(name="丙")]),
    ]
    review_calls: list[int] = []

    async def review_support(fact, _content):
        review_calls.append(fact.chapter_id)
        return SimpleNamespace(prompt_tokens=1, completion_tokens=1)

    state.analysis.extractor.review_support = review_support

    await state.analysis._run_loop_inner("task", "test", 1, 3, force=False)

    from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION

    assert review_calls == [], "非关键章不应跑 grounding"
    assert state.committed == [2]
    assert state.persisted[-1]["fact"].review_mode == "light"
    assert state.persisted[-1]["fact"].source_review_complete is False
    assert state.persisted[-1]["fact"].memory_contract_version == MEMORY_CONTRACT_VERSION, \
        "轻量事实必须带当前合同版本，否则会被判成 legacy"
