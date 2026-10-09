from __future__ import annotations


async def test_get_all_scenes_uses_reader_facing_chapter_number(monkeypatch):
    from src.db import chapter_fact_store
    from src.models.chapter_fact import ChapterFact
    from src.services.entity_aggregator import chapter_facts
    fact = ChapterFact(chapter_id=29, novel_id="novel-1", source_digest="current")

    class FakeResult:
        def all(self):
            return [(29, {"source_digest": "current", "fact_hash": chapter_fact_store._scene_fact_signature(fact),
                "scenes": [{"summary": "终章场景"}]})]

    class FakeSession:
        def __init__(self):
            self.selected_columns = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def execute(self, statement):
            # Avoid compiling the complete ORM statement here: that configures
            # unrelated application mappers which are outside this unit test.
            self.selected_columns = [column.key for column in statement.selected_columns]
            return FakeResult()

    session = FakeSession()
    monkeypatch.setattr(chapter_fact_store, "async_session", lambda: session)
    async def valid_facts(*_args, **_kwargs):
        return [fact]
    monkeypatch.setattr(chapter_facts, "_load_chapter_facts", valid_facts)

    scenes = await chapter_fact_store.get_all_scenes("novel-1")

    assert session.selected_columns[0] == "chapter_num"
    assert scenes == [{"summary": "终章场景", "chapter": 29, "index": 0}]
