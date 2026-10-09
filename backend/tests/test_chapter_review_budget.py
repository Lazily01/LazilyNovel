"""Whole-source review must not repeat a too-small fixed JSON allowance."""
import pytest
from src.extraction.chapter_fact_extractor import ChapterFactExtractor
from src.infra.llm_client import LlmUsage, LLMOutputTruncatedError
from src.models.chapter_fact import ChapterFact, CharacterFact


@pytest.mark.asyncio
async def test_long_review_uses_configured_output_room_without_reextracting():
    class Client:
        max_output_tokens = 16384
        budgets = []
        async def generate(self, **kwargs):
            self.budgets.append(kwargs['max_tokens'])
            return {'closed': [], 'state_updates': []}, LlmUsage()
    client = Client()
    fact = ChapterFact(novel_id='qa', chapter_id=1, characters=[CharacterFact(name='周航')], present_characters=['周航'])
    await ChapterFactExtractor(client)._review_chapter_deltas(fact, '正文' * 7000, '', LlmUsage())
    assert client.budgets == [16384]


@pytest.mark.asyncio
async def test_truncated_review_retries_only_review_and_keeps_failed_usage():
    class Client:
        max_output_tokens = 16384
        budgets = []
        async def generate(self, **kwargs):
            self.budgets.append(kwargs['max_tokens'])
            if len(self.budgets) == 1:
                error = LLMOutputTruncatedError('JSON limit')
                error.usage = LlmUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30)
                raise error
            return {'closed': [], 'state_updates': []}, LlmUsage(prompt_tokens=11, completion_tokens=21, total_tokens=32)
    client = Client(); usage = LlmUsage()
    fact = ChapterFact(novel_id='qa', chapter_id=1, characters=[CharacterFact(name='周航')], present_characters=['周航'])
    await ChapterFactExtractor(client)._review_chapter_deltas(fact, '短章', '', usage)
    assert client.budgets == [8192, 16384]
    assert usage.total_tokens == 62


@pytest.mark.asyncio
async def test_transient_review_disconnect_retries_review_without_losing_primary_fact(monkeypatch):
    import httpx
    from src.extraction.chapter_fact_extractor import extractor as module
    class Client:
        calls = 0
        async def generate(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise httpx.RemoteProtocolError('disconnected')
            return {'closed': [], 'state_updates': []}, LlmUsage()
    async def no_delay(*args): pass
    monkeypatch.setattr(module.asyncio, 'sleep', no_delay)
    client = Client()
    fact = ChapterFact(novel_id='qa', chapter_id=1, characters=[CharacterFact(name='周航')], present_characters=['周航'])
    await ChapterFactExtractor(client)._review_chapter_deltas(fact, '正文', '', LlmUsage())
    assert client.calls == 2
    assert fact.characters[0].name == '周航'
