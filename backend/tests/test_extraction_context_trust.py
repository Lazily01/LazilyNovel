"""Extraction context must not bootstrap stale/unreviewed facts as known canon."""
import pytest

from src.extraction.context_summary_builder import builder


@pytest.mark.asyncio
async def test_extraction_context_reads_only_verified_preceding_facts(monkeypatch):
    async def facts(*args, **kwargs):
        assert kwargs['chapter_end'] == 1
        assert kwargs['verified_only'] is True
        return []

    async def no_dictionary(*args, **kwargs):
        return ''

    monkeypatch.setattr(builder, '_load_chapter_facts', facts)
    context = builder.ContextSummaryBuilder()
    monkeypatch.setattr(context, '_build_dictionary_section', no_dictionary)
    monkeypatch.setattr(context, '_build_world_structure_section', no_dictionary)
    result = await context.build('qa', 2)
    assert '已知人物' not in result and '地点提取规则' in result


@pytest.mark.asyncio
async def test_consistency_world_reads_verified_entities_and_facts(monkeypatch):
    from src.services import consistency_service as service

    async def trusted(*args, **kwargs):
        assert kwargs['chapter_end'] == 1
        assert kwargs['verified_only'] is True
        return []

    async def clues(*args, **kwargs):
        return []

    monkeypatch.setattr(service, 'get_all_entities', trusted)
    monkeypatch.setattr(service, '_load_chapter_facts', trusted)
    monkeypatch.setattr(service, 'get_foreshadowing_list', clues)
    assert await service.load_world_state('qa', chapter_end=1) == '（暂无足够设定信息）'
