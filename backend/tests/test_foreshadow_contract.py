"""Evidence gates must reject invalid identities even when model output says paid_off."""
import json

import pytest
from app.core.analysis_engine import ensure_analysis_engine_importable
ensure_analysis_engine_importable()
from src.models.chapter_fact import ChapterFact, ForeshadowingFact
from src.services import foreshadowing_service as service
from src.extraction.chapter_fact_extractor.extractor import ChapterFactExtractor
from src.infra.llm_client import LlmUsage


def scenario(**changes):
    texts = {1: '父亲留下密信，身世仍是谜。', 3: '密信写明：主角是被收养的遗孤。'}
    origin = service.source_digest(texts[1])
    payoff = dict(name='密信的内容', status='paid_off', payoff_of='203:1:密信的内容',
                  payoff_evidence=texts[3], resolution='解答主角的身世', payoff_reviewed=True,
                  payoff_source_digest=origin)
    payoff.update(changes)
    facts = [ChapterFact(novel_id='203', chapter_id=1, source_digest=origin,
                         foreshadowing=[ForeshadowingFact(name='密信的内容', content=texts[1])]),
             ChapterFact(novel_id='203', chapter_id=3, source_digest=service.source_digest(texts[3]),
                         foreshadowing=[ForeshadowingFact(**payoff)])]
    return facts, texts


def test_valid_identity_quote_versions_and_review_allow_payoff():
    facts, texts = scenario()
    items, events = service._project_foreshadowing('203', facts, texts)
    assert len(items) == 1
    assert items[0]['canonical_id'] == '203:1:密信的内容'
    assert items[0]['status'] == 'paid_off'
    assert events[-1]['kind'] == 'paid_off'


@pytest.mark.parametrize('changes,reason', [
    ({'payoff_of': '999:1:密信的内容'}, 'missing_or_unknown_payoff_target'),
    ({'payoff_of': '203:99:不存在'}, 'missing_or_unknown_payoff_target'),
    ({'payoff_of': None}, 'missing_or_unknown_payoff_target'),
    ({'payoff_evidence': ''}, 'missing_payoff_evidence'),
    ({'resolution': ''}, 'missing_payoff_evidence'),
    ({'payoff_evidence': '一段正文中不存在的解释'}, 'evidence_not_in_chapter'),
    ({'payoff_reviewed': False}, 'semantic_review_unconfirmed'),
    ({'payoff_source_digest': 'old'}, 'payoff_source_version_changed'),
])
def test_invalid_payoff_is_pending_in_list_and_transitions(changes, reason):
    facts, texts = scenario(**changes)
    items, events = service._project_foreshadowing('203', facts, texts)
    assert all(i['status'] == 'pending' for i in items)
    assert reason in items[0]['review_reasons']
    assert all(e['status'] == 'pending' for e in events)


@pytest.mark.parametrize('chapter', [1, 3])
def test_rewritten_source_or_payoff_invalidates_old_review(chapter):
    facts, texts = scenario()
    texts[chapter] += '改写后的新增内容。'
    items, _ = service._project_foreshadowing('203', facts, texts)
    assert items[0]['status'] == 'pending'
    assert 'source_changed_or_unverified' in items[0]['review_reasons']


def test_missing_old_fact_fingerprint_is_not_trusted():
    facts, texts = scenario()
    facts[0].source_digest = ''
    assert service._project_foreshadowing('203', facts, texts)[0][0]['status'] == 'pending'


def test_similar_names_and_descriptions_never_merge_distinct_questions():
    facts = [ChapterFact(novel_id='1', chapter_id=1, foreshadowing=[
        ForeshadowingFact(name=n, content='完全相同的背景，但问题不同')
        for n in ['密信的来历', '密信的内容', '密信', '另一封密信']])]
    items, _ = service._project_foreshadowing('1', facts, {})
    assert len(items) == 4
    assert len({i['canonical_id'] for i in items}) == 4


def test_evidence_bearing_same_name_objects_require_explicit_identity_to_advance():
    facts = [ChapterFact(novel_id='qa', chapter_id=1, foreshadowing=[{
        'name': '纸条上的约定', 'content': '旧票写明天见，谁留下的', 'seed_evidence': '旧票写着明天见。'}]),
        ChapterFact(novel_id='qa', chapter_id=2, foreshadowing=[{
            'name': '纸条上的约定', 'content': '新票写今晚到井边，谁留下的', 'seed_evidence': '新票写着今晚到井边。'}])]
    items, events = service._project_foreshadowing('qa', facts, {})
    assert len(items) == 2
    assert {item['canonical_id'] for item in items} == {'qa:1:纸条上的约定', 'qa:2:纸条上的约定'}
    assert all(item['chapter_count'] == 1 for item in items)
    assert all(event['kind'] == 'planted' for event in events)
    facts[1].foreshadowing[0].canonical_id = 'qa:1:纸条上的约定'
    linked, _ = service._project_foreshadowing('qa', facts, {})
    assert len(linked) == 1 and linked[0]['chapter_count'] == 2


def test_same_name_two_objects_within_one_chapter_keep_unique_ids():
    facts = [ChapterFact(novel_id='qa', chapter_id=1, foreshadowing=[
        {'name': '纸条', 'content': '旧票的作者', 'seed_evidence': '旧票写着明天见。'},
        {'name': '纸条', 'content': '新票的来历', 'seed_evidence': '新票写着今晚到井边。'},
    ])]
    items, _ = service._project_foreshadowing('qa', facts, {})
    assert len(items) == 2
    assert len({item['canonical_id'] for item in items}) == 2


def test_explicit_identity_can_link_a_renamed_payoff():
    facts, texts = scenario(name='身世终于揭晓')
    items, _ = service._project_foreshadowing('203', facts, texts)
    assert len(items) == 1 and items[0]['status'] == 'paid_off'


def test_same_chapter_and_planning_only_are_not_prior_evidence():
    facts, texts = scenario()
    facts[0].chapter_id = 0
    assert all(i['status'] == 'pending' for i in service._project_foreshadowing('203', facts, texts)[0])
    facts, texts = scenario(payoff_of='203:3:密信的内容')
    # An orphan payoff must not manufacture a new pending seed.
    assert service._project_foreshadowing('203', facts[1:], texts)[0] == []


@pytest.mark.asyncio
async def test_independent_review_sets_server_fields_and_accounts_usage():
    facts, texts = scenario()
    target = {'id': '203:1:密信的内容', 'source_chapter': 1, 'source_digest': facts[0].source_digest, 'content': texts[1]}
    class LLM:
        async def generate(self, **kwargs):
            assert '目标问题' in kwargs['system']
            return {'confirmed': [0]}, LlmUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12)
    extractor = ChapterFactExtractor(llm=LLM())
    usage = LlmUsage()
    await extractor._review_payoffs(facts[1], texts[3], 'FS_CANDIDATE '+json.dumps(target), usage)
    assert facts[1].foreshadowing[0].payoff_reviewed
    assert usage.total_tokens == 12
    await extractor._review_payoffs(facts[1], texts[3], '', usage)
    assert not facts[1].foreshadowing[0].payoff_reviewed  # cannot trust self-reported flag


@pytest.mark.asyncio
async def test_semantic_review_rejection_or_failure_stays_unverified():
    facts, texts = scenario()
    target = {'id': '203:1:密信的内容', 'source_chapter': 1, 'source_digest': facts[0].source_digest, 'content': texts[1]}
    class LLM:
        async def generate(self, **kwargs):
            return {'confirmed': []}, LlmUsage()
    extractor = ChapterFactExtractor(llm=LLM())
    await extractor._review_payoffs(facts[1], texts[3], 'FS_CANDIDATE '+json.dumps(target), LlmUsage())
    assert not facts[1].foreshadowing[0].payoff_reviewed


@pytest.mark.asyncio
async def test_forged_review_fields_are_removed_at_extraction_boundary():
    class LLM:
        async def generate(self, **kwargs):
            return {'chapter_id': 3, 'novel_id': '203', 'source_digest': 'forged',
                    'foreshadowing': [{'name': '密信', 'status': 'paid_off',
                                      'payoff_reviewed': True, 'payoff_source_digest': 'forged'}]}, LlmUsage()
    extractor = ChapterFactExtractor(llm=LLM())
    fact, _ = await extractor._call_and_parse('', '', '203', 3, source_text='密信并未解释谜团。')
    assert fact.source_digest == ''
    assert fact.foreshadowing[0].payoff_reviewed is False
    assert fact.foreshadowing[0].payoff_source_digest == ''


def test_ledger_filters_verified_payoffs_and_preserves_original_source():
    from src.extraction.context_summary_builder import ContextSummaryBuilder
    facts, _ = scenario()
    builder = ContextSummaryBuilder()
    section = builder._build_foreshadowing_ledger_section(facts)
    assert '203:1:密信的内容' in section
    assert facts[0].source_digest in section
    assert builder._build_foreshadowing_ledger_section(facts, verified=[{
        'canonical_id': '203:1:密信的内容', 'status': 'paid_off',
    }]) == ''


def test_context_ledger_keeps_same_name_seeds_and_projection_ids():
    from src.extraction.context_summary_builder import ContextSummaryBuilder
    facts = [ChapterFact(novel_id='qa', chapter_id=1, source_digest='origin-one', foreshadowing=[
        {'name': '纸条', 'content': '旧票的作者', 'seed_evidence': '旧票写着明天见。'},
        {'name': '纸条', 'content': '新票的来历', 'seed_evidence': '新票写着今晚到井边。'},
    ]), ChapterFact(novel_id='qa', chapter_id=2, source_digest='origin-two', foreshadowing=[
        {'name': '纸条', 'content': '另一张纸条', 'seed_evidence': '窗边又留下一张纸条。'},
    ])]
    projected, _ = service._project_foreshadowing('qa', facts, {})
    section = ContextSummaryBuilder()._build_foreshadowing_ledger_section(facts, verified=projected)
    candidates = [json.loads(line.removeprefix('FS_CANDIDATE '))
                  for line in section.splitlines() if line.startswith('FS_CANDIDATE ')]
    assert {c['id'] for c in candidates} == {item['canonical_id'] for item in projected}
    assert {c['content'] for c in candidates} == {'旧票的作者', '新票的来历', '另一张纸条'}
    assert {c['source_digest'] for c in candidates} == {'origin-one', 'origin-two'}


def test_context_ledger_preserves_original_question_when_explicitly_advanced():
    from src.extraction.context_summary_builder import ContextSummaryBuilder
    facts = [ChapterFact(novel_id='qa', chapter_id=1, source_digest='origin', foreshadowing=[
        {'name': '纸条', 'content': '纸条的作者是谁', 'seed_evidence': '门下塞进纸条。'},
    ]), ChapterFact(novel_id='qa', chapter_id=2, source_digest='later', foreshadowing=[
        {'name': '约定', 'canonical_id': 'qa:1:纸条', 'content': '约定将带来什么',
         'seed_evidence': '纸条约他第二天见面。'},
    ])]
    section = ContextSummaryBuilder()._build_foreshadowing_ledger_section(facts)
    candidate = json.loads(next(line.removeprefix('FS_CANDIDATE ')
                                for line in section.splitlines() if line.startswith('FS_CANDIDATE ')))
    assert candidate['id'] == 'qa:1:纸条'
    assert candidate['content'] == '纸条的作者是谁'
    assert candidate['source_digest'] == 'origin'


@pytest.mark.asyncio
async def test_ambiguous_legacy_name_override_does_not_close_distinct_questions(monkeypatch):
    from src.db import entity_override_store
    items = [dict(name='纸条', canonical_id=f'qa:{ch}:纸条', status='pending') for ch in (1, 2)]

    async def projection(*args, **kwargs):
        return [dict(item) for item in items], []

    async def overrides(*args):
        return [{'override_type': 'foreshadowing_status', 'override_key': '纸条',
                 'override_json': {'status': 'paid_off'}},
                {'override_type': 'foreshadowing_status', 'override_key': 'qa:2:纸条',
                 'override_json': {'status': 'dropped'}}]

    monkeypatch.setattr(service, '_projection', projection)
    monkeypatch.setattr(entity_override_store, 'load_overrides', overrides)
    result = await service.get_foreshadowing_list('qa')
    assert [item['status'] for item in result] == ['pending', 'dropped']
    assert 'status_source' not in result[0]
    assert result[1]['status_source'] == 'author'


@pytest.mark.asyncio
async def test_review_timeout_is_fail_closed():
    facts, texts = scenario()
    target = {'id': '203:1:密信的内容', 'source_chapter': 1, 'source_digest': facts[0].source_digest, 'content': texts[1]}
    class LLM:
        async def generate(self, **kwargs):
            raise TimeoutError('test')
    await ChapterFactExtractor(llm=LLM())._review_payoffs(facts[1], texts[3], 'FS_CANDIDATE '+json.dumps(target), LlmUsage())
    assert not facts[1].foreshadowing[0].payoff_reviewed


def test_reader_trail_only_shows_verbatim_evidence_and_confirmed_payoffs():
    facts, texts = scenario()
    facts[0].foreshadowing[0].seed_evidence = '父亲留下密信'
    items, _ = service._project_foreshadowing('203', facts, texts, include_trail=True)
    assert [e["kind"] for e in items[0]["trail"]] == ["planted", "paid_off"]
    assert items[0]["trail"][0]["quote"] == "父亲留下密信"
    assert items[0]["trail"][1]["quote"] == texts[3]
    texts[1] = "改写正文"
    items, _ = service._project_foreshadowing('203', facts, texts, include_trail=True)
    assert items[0]["trail"][0]["quote"] == ""
    assert items[0]["trail"][1]["kind"] == "review"
    assert 'trail' not in service._project_foreshadowing('203', facts, texts)[0][0]
