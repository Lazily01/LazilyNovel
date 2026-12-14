"""回归测试：世界观统计字数与地点默认章节范围修复。"""
from __future__ import annotations

from types import SimpleNamespace

from app.core.database import Base, SessionLocal, engine
from shared.models.chapter import Chapter
from shared.models.story import Story
from src.db import main_app_bridge
from src.services.visualization_service import world_data


class _AsyncSessionAdapter:
    def __init__(self) -> None:
        self._db = SessionLocal()

    async def __aenter__(self) -> _AsyncSessionAdapter:
        return self

    async def __aexit__(self, *_args: object) -> None:
        self._db.close()

    async def get(self, model: type, ident: int):
        return self._db.get(model, ident)

    async def execute(self, stmt):
        return self._db.execute(stmt)


async def test_fetch_story_and_list_include_real_word_count(monkeypatch):
    import app.main  # noqa: F401

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    story = Story(user_id=1, title="字数校验书")
    db.add(story)
    db.flush()
    from shared.text_stats import count_content_words

    c1_html = "<p>末班车十三人夜班监控室测试一段话。</p>"
    c2_html = "<p>三号线站务岗夜班调岗通知单与备份卡。</p>"
    expected_words = count_content_words(c1_html) + count_content_words(c2_html)
    db.add_all([
        Chapter(user_id=1, story_id=story.id, chapter_number=1, title="一", novel_content=c1_html),
        Chapter(user_id=1, story_id=story.id, chapter_number=2, title="二", novel_content=c2_html),
    ])
    db.commit()
    sid = story.id
    db.close()

    monkeypatch.setattr(main_app_bridge, "async_session", _AsyncSessionAdapter)

    single = await main_app_bridge.fetch_story(sid)
    all_rows = await main_app_bridge.fetch_all_stories()
    listed = next(row for row in all_rows if row["id"] == sid)

    assert single is not None
    assert single["total_chapters"] == 2
    assert expected_words > 0
    assert single["total_words"] == expected_words
    assert listed["total_words"] == expected_words


async def test_get_world_data_resolves_analyzed_range_when_end_omitted(monkeypatch):
    captured: list[tuple[int, int]] = []

    async def fake_range(_novel_id: str) -> tuple[int, int]:
        return (1, 3)

    async def fake_facts(_novel_id: str, start: int, end: int):
        captured.append((start, end))
        return [
            SimpleNamespace(
                chapter_id=2,
                locations=[
                    SimpleNamespace(
                        name="监控室",
                        type="房间",
                        parent=None,
                        role="setting",
                        description="夜间值班监控室",
                    ),
                ],
                spatial_relationships=[],
            ),
        ]

    async def fake_ws(_novel_id: str):
        return None

    monkeypatch.setattr(world_data, "get_analyzed_range", fake_range)
    monkeypatch.setattr(world_data, "_load_facts_in_range", fake_facts)
    monkeypatch.setattr(world_data.world_structure_store, "load", fake_ws)

    res = await world_data.get_world_data("191", 0, 0)

    assert captured == [(1, 3)]
    assert res["analyzed_range"] == [1, 3]
    assert [loc["name"] for loc in res["locations"]] == ["监控室"]
