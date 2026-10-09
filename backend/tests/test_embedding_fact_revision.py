"""Same-text fact corrections must invalidate old vector documents immediately."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from src.extraction.semantic_review import MEMORY_CONTRACT_VERSION
import app.models  # Register the shared Chapter relationships for SQL compilation.

from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from src.db import chapter_fact_store
from src.extraction.semantic_review import collect_claims, project_semantic_fact
from src.models.chapter_fact import ChapterFact, FactSemanticReview
from src.services import embedding_service as service
from src.services import foreshadowing_service
from src.services.entity_aggregator import chapter_facts
from src.services.foreshadowing_service import source_digest


def _fact(body, **kwargs):
    fact = ChapterFact(novel_id="qa", chapter_id=1, source_digest=source_digest(body),
        memory_contract_version=MEMORY_CONTRACT_VERSION, source_review_complete=True, present_characters=[], **kwargs)
    fact.semantic_reviews = [FactSemanticReview(claim_id=claim["id"],
        **{key: value for key, value in claim.items() if key != "id"},
        verdict="supported", reason="test direct-source review", support_evidence=body,
    ) for claim in collect_claims(fact)]
    return fact


@pytest.mark.asyncio
async def test_verified_projection_with_removed_scene_field_remains_indexable(monkeypatch):
    body = '宁安站在门口。'
    fact = _fact(body, scene_contexts=[{'narrative_frame': 'current', 'location': '门口',
        'location_evidence': body, 'environment': '宁安在挥手', 'environment_evidence': body}])
    for review in fact.semantic_reviews:
        if review.kind == 'environment':
            review.verdict = 'rejected'
    projected = project_semantic_fact(fact)

    async def loaded(*args, **kwargs):
        return [projected]

    monkeypatch.setattr(chapter_facts, '_load_chapter_facts', loaded)
    data = await service._current_embedding_facts('qa')
    assert data[1] is not None
    assert data[1]['scene_contexts'][0]['environment'] == ''


@pytest.mark.asyncio
async def test_filtered_scene_vector_write_matches_the_committed_raw_fact(vector_state):
    state = vector_state
    state.fact = _fact(state.body, scene_contexts=[{'narrative_frame': 'current', 'location': '门口',
        'location_evidence': state.body, 'environment': '宁安在挥手', 'environment_evidence': state.body}])
    for review in state.fact.semantic_reviews:
        if review.kind == 'environment':
            review.verdict = 'rejected'
    data = state.fact.model_dump()
    await service.index_chapter('qa', 1, state.body, service.build_fact_summary(data))
    assert await service.vectors_cover_fact('qa', 1, source_digest(state.body), data)
    assert '挥手' not in state.chapters[1].doc


@pytest.fixture
def vector_state(monkeypatch):
    body = "宁安刚拿出银针，还未开始施针。"
    state = SimpleNamespace(body=body, fact=_fact(body), chapters={}, entities={},
        calls=[], commits=0, open_sessions=0, writes=[], on_embed=None,
        bodies={1: body}, fact_reads=0, on_fact_read=None, query_offsets=[])
    fn = SimpleNamespace(base_url="https://embedding.example/v1", model="current")
    state.space = service._embedding_space_id(fn, 1024)

    def embedding(texts):
        assert state.open_sessions == 0  # No source/fact locks during provider work.
        state.calls.append(list(texts))
        if state.on_embed:
            state.on_embed()
        return [[1.0] + [0.0] * 1023 for _ in texts], state.space

    async def source(*_args, **_kwargs):
        return {**state.bodies, 1: state.body}

    async def facts(*_args, **_kwargs):
        state.fact_reads += 1
        if state.on_fact_read:
            state.on_fact_read(state.fact_reads)
        return [project_semantic_fact(state.fact)] if state.fact is not None else []

    async def lock_source(_session, _novel, _chapter, expected):
        return (1, None) if expected == state.body else None

    class Session:
        async def __aenter__(self):
            state.open_sessions += 1
            return self

        async def __aexit__(self, *_args):
            state.open_sessions -= 1

        async def scalar(self, statement):
            if "analyzer_chapter_facts.fact_json" in str(statement):
                return state.fact.model_dump() if state.fact is not None else None
            return 701

        async def get(self, _model, identity):
            return state.chapters.get(identity[1])

        async def execute(self, statement):
            if getattr(statement, "is_insert", False):
                params = statement.compile().params
                state.writes.append(str(statement))
                if statement.table.name == "analyzer_chapter_embeddings":
                    state.chapters[params["chapter_num"]] = SimpleNamespace(**{
                        key: params[key] for key in ("chapter_num", "doc", "source_digest", "embedding_space_id", "embedding")
                    }, distance=0.1)
                else:
                    state.entities[params["eid"]] = SimpleNamespace(**{
                        key: params[key] for key in ("eid", "name", "type", "first_chapter", "source_chapter",
                                                    "doc", "source_digest", "embedding_space_id", "embedding")
                    }, distance=0.1)
                return SimpleNamespace(rowcount=1)
            if "analyzer_chapter_embeddings" in str(statement):
                rows = list(state.chapters.values())
            else:
                rows = list(state.entities.values())
            if statement._limit_clause is not None:
                offset = statement._offset_clause.value if statement._offset_clause is not None else 0
                state.query_offsets.append(offset)
                rows = rows[offset:offset + statement._limit_clause.value]
            result = SimpleNamespace(all=lambda: rows)
            result.scalars = lambda: result
            return result

        async def commit(self):
            state.commits += 1

    monkeypatch.setattr(service, "async_session", Session)
    monkeypatch.setattr(service, "_get_embed_fn", lambda: fn)
    monkeypatch.setattr(service, "_embed_with_space", embedding)
    monkeypatch.setattr(foreshadowing_service, "_load_source_texts", source)
    monkeypatch.setattr(chapter_facts, "_load_chapter_facts", facts)
    monkeypatch.setattr(chapter_fact_store, "_lock_current_source", lock_source)
    return state


def _chapter_row(state, doc):
    return SimpleNamespace(chapter_num=1, doc=doc, source_digest=source_digest(state.body),
        embedding_space_id=state.space, embedding=[1.0] + [0.0] * 1023, distance=0.01)


def _entity_row(state, name, doc):
    return SimpleNamespace(eid=f"person_{name}", name=name, type="person", first_chapter=1,
        source_chapter=1, source_digest=source_digest(state.body), embedding_space_id=state.space,
        doc=doc, embedding=[1.0] + [0.0] * 1023, distance=0.01)


@pytest.mark.asyncio
async def test_legacy_unverified_projection_coverage_returns_false_without_provider_call(vector_state):
    state = vector_state
    state.fact = _fact(state.body, events=[{"summary": "宁安拿出银针", "type": "其他", "actor": "宁安",
        "participants": ["宁安"], "evidence": state.body, "narrative_frame": "current"}])
    state.fact.memory_contract_version = MEMORY_CONTRACT_VERSION - 1
    state.fact.source_review_signature = "changed-paid-candidate"
    assert not await service.vectors_cover_fact("qa", 1, source_digest(state.body), state.fact.model_dump())
    assert not state.calls and not state.writes


@pytest.mark.asyncio
async def test_same_body_corrected_event_cannot_be_recalled_from_old_chapter_document(vector_state):
    state = vector_state
    state.chapters[1] = _chapter_row(state, service._chapter_document(state.body, "宁安已经治愈林悦"))
    assert await service.search_chapters("qa", "施针") == []
    assert len(state.calls) == 1  # The requested query only; no repair/generation call.
    assert not state.writes
    assert not await service.vectors_cover_fact("qa", 1, source_digest(state.body), state.fact.model_dump())
    assert len(state.calls) == 1  # Coverage remains free.


@pytest.mark.asyncio
async def test_current_chapter_document_is_recalled_and_rebuild_uses_only_current_fact(vector_state):
    state = vector_state
    state.fact = _fact(state.body, events=[{"summary": "宁安拿出银针", "type": "其他", "actor": "宁安",
        "participants": ["宁安"], "evidence": state.body, "narrative_frame": "current"}])
    current = service.build_fact_summary(state.fact.model_dump())
    await service.index_chapter("qa", 1, state.body, current)
    hits = await service.search_chapters("qa", "银针")
    assert len(hits) == 1 and "宁安拿出银针" in hits[0]["document"]
    assert "治愈" not in hits[0]["document"]
    assert await service.vectors_cover_fact("qa", 1, source_digest(state.body), state.fact.model_dump())


@pytest.mark.asyncio
async def test_removed_global_character_cannot_return_as_an_entity_even_if_body_sha_is_unchanged(vector_state):
    state = vector_state
    state.entities["person_林悦"] = _entity_row(state, "林悦", "人物: 林悦 | 外貌: 已经痊愈")
    assert await service.search_entities("qa", "林悦") == []
    assert len(state.calls) == 1 and not state.writes


@pytest.mark.asyncio
async def test_unnamed_local_person_does_not_revive_the_previous_global_identity(vector_state):
    state = vector_state
    state.fact = _fact(state.body, local_participants=[{"name": "门边的病人"}])
    state.entities["person_林悦"] = _entity_row(state, "林悦", "人物: 林悦 | 外貌: 重病")
    assert await service.search_entities("qa", "病人") == []
    assert service._entity_rows_from_fact(1, state.fact.model_dump()) == []


@pytest.mark.asyncio
async def test_rejected_character_state_invalidates_old_entity_document(vector_state):
    state = vector_state
    state.fact = _fact(state.body, characters=[{"name": "宁安", "appearance": "已经治愈林悦",
        "appearance_evidence": state.body, "appearance_frame": "current"}])
    next(review for review in state.fact.semantic_reviews if review.kind == "state").verdict = "rejected"
    state.entities["person_宁安"] = _entity_row(state, "宁安", "人物: 宁安 | 外貌: 已经治愈林悦")
    assert await service.search_entities("qa", "治愈") == []
    await service.index_entities_from_fact("qa", 1, state.fact.model_dump())
    assert state.entities["person_宁安"].doc == "人物: 宁安"
    assert len(await service.search_entities("qa", "宁安")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["chapter", "entity", "coverage"])
async def test_incomplete_new_review_never_makes_a_paid_index_call(vector_state, kind):
    state = vector_state
    state.fact = _fact(state.body, characters=[{"name": "宁安"}])
    state.fact.source_review_complete = False
    before = deepcopy(state.fact.model_dump())
    if kind == "coverage":
        assert not await service.vectors_cover_fact("qa", 1, source_digest(state.body), before)
    else:
        with pytest.raises(RuntimeError, match="复核"):
            if kind == "chapter":
                await service.index_chapter("qa", 1, state.body, service.build_fact_summary(before))
            else:
                await service.index_entities_from_fact("qa", 1, before)
    assert state.calls == [] and state.writes == []
    assert state.fact.model_dump() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["chapter", "entity"])
async def test_old_same_source_input_is_rejected_before_paid_embedding(vector_state, kind):
    state = vector_state
    old = _fact(state.body, characters=[{"name": "林悦", "appearance": "已经痊愈"}],
        events=[{"summary": "林悦已经痊愈", "type": "其他", "actor": "林悦", "participants": ["林悦"],
                 "evidence": state.body, "narrative_frame": "current"}])
    if kind == 'chapter':
        with pytest.raises(RuntimeError, match="当前事实"):
            await service.index_chapter("qa", 1, state.body, service.build_fact_summary(old.model_dump()))
    else:
        # The only entity is an unsourced leftover name. Dropping it yields a
        # zero-call/no-write operation rather than indexing that false person.
        await service.index_entities_from_fact("qa", 1, old.model_dump())
    assert state.calls == [] and state.writes == []


@pytest.mark.asyncio
async def test_stale_description_of_source_named_person_is_rejected_before_paid_embedding(vector_state):
    state = vector_state
    state.fact = _fact(state.body, characters=[{'name': '宁安', 'appearance': '尚未施针'}])
    old = _fact(state.body, characters=[{'name': '宁安', 'appearance': '已经完成治疗'}])
    with pytest.raises(RuntimeError, match='当前事实'):
        await service.index_entities_from_fact('qa', 1, old.model_dump())
    assert state.calls == [] and state.writes == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["chapter", "entity"])
async def test_fact_correction_during_embedding_cannot_overwrite_new_same_body_index(vector_state, kind):
    state = vector_state
    old = _fact(state.body, characters=[{"name": "宁安", "appearance": "仍然重病",
        "appearance_frame": "current", "appearance_evidence": state.body}],
        events=[{"summary": "宁安开始施针", "type": "其他", "actor": "宁安", "participants": ["宁安"],
                 "evidence": state.body, "narrative_frame": "current"}])
    state.fact = old
    newer = _fact(state.body, characters=[{"name": "宁安"}])

    def correct():
        state.fact = newer
        state.chapters[1] = _chapter_row(state, service._chapter_document(state.body, service.build_fact_summary(newer.model_dump())))
        state.entities["person_宁安"] = _entity_row(state, "宁安", "人物: 宁安")

    state.on_embed = correct
    with pytest.raises(RuntimeError, match="已变化"):
        if kind == "chapter":
            await service.index_chapter("qa", 1, state.body, service.build_fact_summary(old.model_dump()))
        else:
            await service.index_entities_from_fact("qa", 1, old.model_dump())
    assert len(state.calls) == 1 and not state.writes
    assert state.chapters[1].doc == service._chapter_document(state.body, service.build_fact_summary(newer.model_dump()))
    assert state.entities["person_宁安"].doc == "人物: 宁安"


@pytest.mark.asyncio
async def test_no_fact_allows_only_a_raw_source_document_and_no_unknown_summary(vector_state):
    state = vector_state
    state.fact = None
    with pytest.raises(RuntimeError, match="摘要"):
        await service.index_chapter("qa", 1, state.body, "未经核验的状态")
    assert state.calls == []
    await service.index_chapter("qa", 1, state.body)
    assert (await service.search_chapters("qa", "银针"))[0]["document"] == state.body


@pytest.mark.asyncio
async def test_index_provider_failure_preserves_the_current_vector_document(vector_state):
    state = vector_state
    doc = service._chapter_document(state.body)
    state.chapters[1] = _chapter_row(state, doc)

    def fail():
        raise RuntimeError("provider connection lost")

    state.on_embed = fail
    with pytest.raises(RuntimeError, match="connection lost"):
        await service.index_chapter("qa", 1, state.body)
    assert state.chapters[1].doc == doc and not state.writes and len(state.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["chapter", "entity"])
async def test_invalid_nearest_documents_do_not_hide_a_valid_later_candidate(vector_state, kind):
    state = vector_state
    if kind == "chapter":
        for number in range(1, 5):
            state.bodies[number] = state.body
            row = _chapter_row(state, "已被纠正的旧摘要" if number < 4 else state.body)
            row.chapter_num = number
            state.chapters[number] = row
        hits = await service.search_chapters("qa", "银针", n_results=1)
        assert hits[0]["chapter_num"] == 4
    else:
        state.fact = _fact(state.body, characters=[{"name": "宁安"}])
        for number in range(3):
            name = f"错误人物{number}"
            state.entities[f"person_{name}"] = _entity_row(state, name, f"人物: {name}")
        state.entities["person_宁安"] = _entity_row(state, "宁安", "人物: 宁安")
        hits = await service.search_entities("qa", "银针", n_results=1)
        assert hits[0]["name"] == "宁安"
    assert state.query_offsets == [0, 3]
    assert len(state.calls) == 1 and len(hits) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["chapter", "entity"])
async def test_search_rechecks_fact_correction_before_returning_the_document(vector_state, kind):
    state = vector_state
    state.fact = _fact(state.body, characters=[{"name": "宁安", "appearance": "仍然重病",
        "appearance_frame": "current", "appearance_evidence": state.body}],
        events=[{"summary": "宁安开始施针", "type": "其他", "actor": "宁安", "participants": ["宁安"],
                 "evidence": state.body, "narrative_frame": "current"}])
    state.chapters[1] = _chapter_row(state, service._chapter_document(state.body, service.build_fact_summary(state.fact.model_dump())))
    state.entities["person_宁安"] = _entity_row(state, "宁安", "人物: 宁安 | 外貌: 仍然重病")

    def correct_before_publish(read_number):
        if read_number == 2:
            state.fact = _fact(state.body, characters=[{"name": "宁安"}])

    state.on_fact_read = correct_before_publish
    if kind == "chapter":
        assert await service.search_chapters("qa", "银针") == []
    else:
        assert await service.search_entities("qa", "宁安") == []
    assert len(state.calls) == 1 and not state.writes


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "old_value", "new_value"), [
    ("actor", "宁安", "林悦"),
    ("narrative_frame", "current", "flashback"),
    ("participants", ["宁安"], ["宁安", "林悦"]),
    ("location", "屋内", "门边"),
])
async def test_event_attribution_frame_and_location_changes_invalidate_same_summary(vector_state, field, old_value, new_value):
    state = vector_state
    # 地点守卫落地后，无引文支持的 location 不再进摘要（两个值都会被清成
    # None，新旧文档反而一致）；这里给事件一条真实含两个地点的引文。
    event = {"summary": "两人来到门边", "type": "其他", "actor": "宁安", "participants": ["宁安", "林悦"],
             "evidence": "宁安在屋内说话，两人来到门边。", "narrative_frame": "current", "location": "屋内"}
    event[field] = old_value
    old = _fact(state.body, events=[event])
    old_doc = service._chapter_document(state.body, service.build_fact_summary(old.model_dump()))
    event[field] = new_value
    state.fact = _fact(state.body, events=[event])
    assert old.events[0].summary == state.fact.events[0].summary
    state.chapters[1] = _chapter_row(state, old_doc)
    assert service._chapter_document(state.body, service.build_fact_summary(state.fact.model_dump())) != old_doc
    assert not await service.vectors_cover_fact("qa", 1, source_digest(state.body), state.fact.model_dump())
    assert state.calls == []
    assert await service.search_chapters("qa", "门边") == []


def test_rejected_events_never_reappear_in_a_summary_of_raw_paid_fact():
    body = "宁安拿出银针。"
    fact = _fact(body, events=[{"summary": "宁安已经治愈林悦", "type": "其他", "actor": "宁安",
        "participants": ["宁安", "林悦"], "evidence": body, "narrative_frame": "current"}])
    next(review for review in fact.semantic_reviews if review.kind == "event").verdict = "rejected"
    assert "治愈" not in service.build_fact_summary(fact.model_dump())


def test_unordered_participants_do_not_change_the_document_or_guess_the_actor():
    body = "宁安和林悦一起搬桌子。"
    event = {"summary": "宁安和林悦搬桌子", "type": "其他", "actor": None,
             "participants": ["林悦", "宁安"], "evidence": body, "narrative_frame": "current"}
    first = _fact(body, events=[event])
    event["participants"] = ["宁安", "林悦"]
    second = _fact(body, events=[event])
    assert service.build_fact_summary(first.model_dump()) == service.build_fact_summary(second.model_dump())
    assert "执行者未单独归属" in service.build_fact_summary(second.model_dump())


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "incorrect"), [("name", "旧名字"), ("type", "org")])
async def test_coverage_must_not_skip_a_needed_entity_metadata_correction(vector_state, field, incorrect):
    state = vector_state
    state.fact = _fact(state.body, characters=[{"name": "宁安"}])
    state.chapters[1] = _chapter_row(state, service._chapter_document(state.body, service.build_fact_summary(state.fact.model_dump())))
    state.entities["person_宁安"] = _entity_row(state, "宁安", "人物: 宁安")
    setattr(state.entities["person_宁安"], field, incorrect)
    assert not await service.vectors_cover_fact("qa", 1, source_digest(state.body), state.fact.model_dump())
    assert state.calls == []
    await service.index_entities_from_fact("qa", 1, state.fact.model_dump())
    assert await service.vectors_cover_fact("qa", 1, source_digest(state.body), state.fact.model_dump())


@pytest.mark.asyncio
@pytest.mark.parametrize(("main_story", "live", "expected", "missing", "deletes"), [
    (True, "新版本B", "旧版本A", False, 0),
    (False, "新版本B", "旧版本A", False, 0),
    (True, "新版本B", "新版本B", False, 2),
    (False, "新版本B", "新版本B", False, 2),
    (True, "", "", False, 2),
    (False, "", "", False, 2),
    (True, "新版本B", "", False, 0),
    (True, "", "", True, 0),
])
async def test_guarded_vector_cleanup_locks_live_source_and_preserves_a_newer_version(
    monkeypatch, main_story, live, expected, missing, deletes,
):
    from src.db import main_app_bridge
    state = {"deletes": [], "locks": [], "commits": 0}

    async def facts(*_args):
        return []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def execute(self, statement):
            if getattr(statement, "is_delete", False):
                state["deletes"].append(statement.table.name)
                return SimpleNamespace(rowcount=1)
            sql = str(statement)
            if "analyzer_entity_embeddings.eid" in sql:
                prior = SimpleNamespace(eid="person_旧人物", doc="旧人物", source_chapter=1,
                    source_digest=None, embedding_space_id=None)
                return SimpleNamespace(all=lambda: [prior])
            assert "FOR UPDATE" in sql
            state["locks"].append(sql)
            if "analyzer_chapters.content" in sql:
                result = SimpleNamespace(content=live)
            else:
                result = None if missing else SimpleNamespace(novel_content=f"<p>{live}</p>")
            return SimpleNamespace(first=lambda: result)

        async def commit(self):
            state["commits"] += 1

    monkeypatch.setattr(service, "async_session", Session)
    monkeypatch.setattr(chapter_fact_store, "get_all_chapter_facts", facts)
    monkeypatch.setattr(main_app_bridge, "to_main_story_id", lambda *_args: 12 if main_story else None)
    await service.delete_chapter_vectors("12", 1, expected_source_digest=source_digest(expected))
    assert len(state["deletes"]) == deletes
    assert state["commits"] == int(bool(deletes))
    assert len(state["locks"]) == (2 if main_story else 1)


@pytest.mark.asyncio
async def test_explicit_unguarded_vector_cleanup_remains_compatible(monkeypatch):
    statements = []

    async def facts(*_args):
        return []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def execute(self, statement):
            if not getattr(statement, "is_delete", False):
                prior = SimpleNamespace(eid="person_旧人物", doc="旧人物", source_chapter=1,
                    source_digest=None, embedding_space_id=None)
                return SimpleNamespace(all=lambda: [prior])
            assert getattr(statement, "is_delete", False)
            statements.append(statement)
            return SimpleNamespace(rowcount=1)

        async def commit(self):
            pass

    monkeypatch.setattr(service, "async_session", Session)
    monkeypatch.setattr(chapter_fact_store, "get_all_chapter_facts", facts)
    await service.delete_chapter_vectors("qa", 1)
    assert len(statements) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("concurrent", ["new_same_book", "new_other_book", "changed_document", "new_fact_reference"])
async def test_orphan_cleanup_cannot_delete_entities_committed_after_its_old_fact_ledger(monkeypatch, concurrent):
    old = SimpleNamespace(eid="person_宁安", doc="旧描述", source_chapter=3,
        source_digest="old-source", embedding_space_id="space")
    state = {"entities": {("qa", old.eid): deepcopy(old)}, "references": set(), "deletes": []}

    async def old_fact_ledger(*_args):
        # Capture an empty fact ledger, then commit chapter C's new state before
        # returning it to the older cleanup of chapter A.
        if concurrent in ("new_same_book", "new_other_book"):
            book = "qa" if concurrent == "new_same_book" else "another-book"
            new = SimpleNamespace(eid="person_林悦", doc="C章新描述", source_chapter=3,
                source_digest="new-source", embedding_space_id="space")
            state["entities"][(book, new.eid)] = new
        elif concurrent == "changed_document":
            state["entities"][("qa", old.eid)].doc = "C章同正文的新描述"
        else:
            state["references"].add(("qa", "宁安"))
        return []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def execute(self, statement):
            if not getattr(statement, "is_delete", False):
                assert statement.compile().params["novel_id_1"] == "qa"
                return SimpleNamespace(all=lambda: [deepcopy(old)])
            if statement.table.name == "analyzer_chapter_embeddings":
                return SimpleNamespace(rowcount=1)
            compiled = statement.compile()
            params = compiled.params
            assert "IS NOT DISTINCT FROM" in str(compiled)
            assert "NOT (EXISTS" in str(compiled) and "@>" in str(compiled)
            assert params["novel_id_1"] == "qa" and params["eid_1"] == old.eid
            current = state["entities"].get(("qa", params["eid_1"]))
            matches = current and all(getattr(current, field) == params[f"{field}_1"] for field in
                ("doc", "source_chapter", "source_digest", "embedding_space_id"))
            if matches and ("qa", "宁安") not in state["references"]:
                state["deletes"].append(old.eid)
                del state["entities"][("qa", old.eid)]
            return SimpleNamespace(rowcount=int(bool(matches)))

        async def commit(self):
            pass

    monkeypatch.setattr(service, "async_session", Session)
    monkeypatch.setattr(chapter_fact_store, "get_all_chapter_facts", old_fact_ledger)
    await service.delete_chapter_vectors("qa", 1)
    if concurrent in ("new_same_book", "new_other_book"):
        book = "qa" if concurrent == "new_same_book" else "another-book"
        assert state["entities"][(book, "person_林悦")].doc == "C章新描述"
        assert state["deletes"] == [old.eid]
    else:
        assert ("qa", old.eid) in state["entities"] and state["deletes"] == []
