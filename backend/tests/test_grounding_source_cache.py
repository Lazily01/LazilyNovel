import pytest

from src.models.chapter_fact import ChapterFact
from src.services import hallucination_filter as service


@pytest.mark.asyncio
async def test_same_chapter_count_edits_and_alias_changes_cannot_reuse_grounding(monkeypatch):
    state = {"corpus": "沈宁回到了家。"}
    async def corpus(_novel):
        return 1, state["corpus"]
    async def facts(*args, **kwargs):
        return []
    monkeypatch.setattr(service, "_get_corpus", corpus)
    from src.services.entity_aggregator import chapter_facts
    monkeypatch.setattr(chapter_facts, "_load_chapter_facts", facts)
    service.invalidate_cache("cache-proof")
    assert await service.get_ungrounded_persons("cache-proof", {"周航"}, {}) == {"周航"}
    state["corpus"] = "周航回到了家。"
    assert await service.get_ungrounded_persons("cache-proof", {"周航"}, {}) == set()
    state["corpus"] = "小周回到了家。"
    assert await service.get_ungrounded_persons("cache-proof", {"周航"}, {"小周": "周航"}) == set()
    assert await service.get_ungrounded_persons("cache-proof", {"周航"}, {}) == {"周航"}


@pytest.mark.asyncio
async def test_sourced_qualified_parent_is_not_removed_again_by_literal_name_filter(monkeypatch):
    body = "沈宁扶起父亲。"
    async def corpus(_novel):
        return 1, body
    async def facts(*args, **kwargs):
        return [ChapterFact(novel_id="family", chapter_id=1, source_digest="verified",
            characters=[{"name": "沈宁"}, {"name": "沈宁的父亲"}],
            relationships=[{"person_a": "沈宁", "person_b": "沈宁的父亲", "relation_type": "父子", "evidence": body}])]
    monkeypatch.setattr(service, "_get_corpus", corpus)
    from src.services.entity_aggregator import chapter_facts
    monkeypatch.setattr(chapter_facts, "_load_chapter_facts", facts)
    service.invalidate_cache("family")
    assert await service.get_ungrounded_persons("family", {"沈宁的父亲", "不存在的人"}, {}) == {"不存在的人"}
